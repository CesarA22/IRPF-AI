"""Contas (`usuarios`) e a auditoria delas (`auditoria_contas`): #201, ADR 0015.

A senha só passa por aqui como hash argon2id. A auditoria é só de inclusão, na MESMA transação da
mudança. Subir `versao_sessao` invalida todas as sessões abertas da conta (`api/session.py`
confere a versão a cada requisição).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from sqlalchemy import case, exists, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from irpf_ai.core.security import id_opaco
from irpf_ai.db.models import EventoDaConta, Papel, auditoria_contas, conversas, usuarios

ResultadoDoBootstrap = Literal["criado", "reativado", "ja_ha_admin", "sem_senha"]


@dataclass(frozen=True, slots=True)
class Conta:
    id: str
    usuario: str
    nome: str
    papel: Papel
    ativa: bool
    troca_de_senha_obrigatoria: bool
    temporaria_vencida: bool  # na hora do banco
    versao_sessao: int
    senha_hash: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Adocao:
    adotadas: int
    pendentes: int  # ficaram sem dono: a conta APP_USER não é admin ativo


class ContaStore(Protocol):
    async def por_login(self, login: str) -> Conta | None: ...

    async def por_id(self, conta_id: str) -> Conta | None: ...

    async def registrar_login(self, conta: Conta, *, novo_hash: str | None) -> None: ...

    async def auditar(
        self, evento: EventoDaConta, *, ator_id: str | None, alvo_id: str | None
    ) -> None: ...

    async def trocar_senha(self, conta: Conta, *, novo_hash: str) -> Conta | None:
        """A conta com a versão nova. None se, na hora de gravar, `conta` foi desativada, mudou de
        versão (outra troca, redefinição, papel) ou a temporária venceu."""
        ...

    async def ha_admin_ativo(self) -> bool: ...

    async def garantir_admin(
        self, *, login: str, nome: str, senha_hash: str | None
    ) -> ResultadoDoBootstrap: ...

    async def adotar_conversas(self, login: str) -> Adocao: ...


_COLUNAS = (
    usuarios.c.id,
    usuarios.c.usuario,
    usuarios.c.nome,
    usuarios.c.papel,
    usuarios.c.ativa,
    usuarios.c.troca_de_senha_obrigatoria,
    (func.coalesce(usuarios.c.senha_temporaria_expira_em <= func.now(), False)).label(
        "temporaria_vencida"
    ),
    usuarios.c.versao_sessao,
    usuarios.c.senha_hash,
)
_HA_ADMIN = select(exists().where(usuarios.c.papel == "admin", usuarios.c.ativa))


def _conta(linha: Any) -> Conta:
    return Conta(**linha._mapping)


async def registrar(
    conn: AsyncConnection,
    evento: EventoDaConta,
    *,
    ator_id: str | None,
    alvo_id: str | None,
    campos: Sequence[str] | None = None,
) -> None:
    """Um evento na auditoria: quem fez, sobre quem e, na alteração, só os NOMES dos campos."""
    await conn.execute(
        insert(auditoria_contas).values(
            evento=evento,
            ator_id=ator_id,
            alvo_id=alvo_id,
            campos=list(campos) if campos is not None else None,
        )
    )


class PostgresContas:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def por_login(self, login: str) -> Conta | None:
        return await self._uma(usuarios.c.usuario == login)

    async def por_id(self, conta_id: str) -> Conta | None:
        return await self._uma(usuarios.c.id == conta_id)

    async def _uma(self, condicao: Any) -> Conta | None:
        async with self._engine.connect() as conn:
            linha = (await conn.execute(select(*_COLUNAS).where(condicao))).one_or_none()
        return _conta(linha) if linha is not None else None

    async def registrar_login(self, conta: Conta, *, novo_hash: str | None) -> None:
        valores: dict[str, Any] = {"ultimo_acesso_em": func.now()}
        if novo_hash is not None:  # nunca por cima de uma troca feita no meio do login
            valores["senha_hash"] = case(
                (usuarios.c.senha_hash == conta.senha_hash, novo_hash), else_=usuarios.c.senha_hash
            )
        async with self._engine.begin() as conn:
            await conn.execute(update(usuarios).where(usuarios.c.id == conta.id).values(**valores))
            await registrar(conn, "login", ator_id=conta.id, alvo_id=conta.id)

    async def auditar(
        self, evento: EventoDaConta, *, ator_id: str | None, alvo_id: str | None
    ) -> None:
        async with self._engine.begin() as conn:
            await registrar(conn, evento, ator_id=ator_id, alvo_id=alvo_id)

    async def trocar_senha(self, conta: Conta, *, novo_hash: str) -> Conta | None:
        comando = (
            update(usuarios)
            # Conferido na escrita, pelo relógio do banco: o argon2 demora, e a mudança
            # concorrente vence.
            .where(
                usuarios.c.id == conta.id,
                usuarios.c.ativa,
                usuarios.c.versao_sessao == conta.versao_sessao,
                or_(
                    usuarios.c.senha_temporaria_expira_em.is_(None),
                    usuarios.c.senha_temporaria_expira_em > func.clock_timestamp(),
                ),
            )
            .values(
                senha_hash=novo_hash,
                senha_alterada_em=func.now(),
                troca_de_senha_obrigatoria=False,
                senha_temporaria_expira_em=None,
                versao_sessao=usuarios.c.versao_sessao + 1,
            )
            .returning(*_COLUNAS)
        )
        async with self._engine.begin() as conn:
            linha = (await conn.execute(comando)).one_or_none()
            if linha is None:
                return None
            await registrar(conn, "senha_trocada", ator_id=conta.id, alvo_id=conta.id)
            await registrar(conn, "sessoes_invalidadas", ator_id=conta.id, alvo_id=conta.id)
        return _conta(linha)

    async def ha_admin_ativo(self) -> bool:
        async with self._engine.connect() as conn:
            return bool(await conn.scalar(_HA_ADMIN))

    async def garantir_admin(
        self, *, login: str, nome: str, senha_hash: str | None
    ) -> ResultadoDoBootstrap:
        """Sem admin ativo, cria a conta `login` como admin ou, se ela já existe, a reativa como
        admin SEM tocar na senha gravada (decisão do Maestro na #201). A trava serializa réplicas
        que sobem juntas."""
        trava = func.pg_advisory_xact_lock(func.hashtextextended("irpf:bootstrap_admin", 0))
        async with self._engine.begin() as conn:
            await conn.execute(select(trava))
            if await conn.scalar(_HA_ADMIN):
                return "ja_ha_admin"
            linha = (
                await conn.execute(
                    select(usuarios.c.id, usuarios.c.papel, usuarios.c.ativa)
                    .where(usuarios.c.usuario == login)
                    .with_for_update()
                )
            ).one_or_none()
            if linha is not None:
                campos = [
                    nome_do_campo
                    for nome_do_campo, mudou in (
                        ("papel", linha.papel != "admin"),
                        ("ativa", not linha.ativa),
                    )
                    if mudou
                ]
                await conn.execute(
                    update(usuarios)
                    .where(usuarios.c.id == linha.id)
                    .values(papel="admin", ativa=True, versao_sessao=usuarios.c.versao_sessao + 1)
                )
                await registrar(
                    conn, "usuario_alterado", ator_id=None, alvo_id=linha.id, campos=campos
                )
                await registrar(conn, "sessoes_invalidadas", ator_id=None, alvo_id=linha.id)
                return "reativado"
            if senha_hash is None:
                return "sem_senha"
            conta_id = id_opaco()
            await conn.execute(
                insert(usuarios).values(
                    id=conta_id,
                    usuario=login,
                    nome=nome,
                    papel="admin",
                    senha_hash=senha_hash,
                    senha_alterada_em=func.now(),
                )
            )
            await registrar(conn, "usuario_criado", ator_id=None, alvo_id=conta_id)
            return "criado"

    async def adotar_conversas(self, login: str) -> Adocao:
        """As conversas sem dono (de antes das contas) vão SÓ para a conta `login`, quando ela é
        admin ativo. Senão ficam sem dono, invisíveis para todos, e nunca vão para outro admin
        (decisão do Maestro no #317)."""
        dono = select(usuarios.c.id).where(
            usuarios.c.usuario == login, usuarios.c.papel == "admin", usuarios.c.ativa
        )
        sem_dono = conversas.c.dono_id.is_(None)
        async with self._engine.begin() as conn:
            dono_id = await conn.scalar(dono)
            if dono_id is not None:
                resultado = await conn.execute(
                    update(conversas).where(sem_dono).values(dono_id=dono_id)
                )
                return Adocao(adotadas=int(resultado.rowcount), pendentes=0)
            total = select(func.count()).select_from(conversas).where(sem_dono)
            return Adocao(adotadas=0, pendentes=int(await conn.scalar(total) or 0))
