"""Conversas da interface de chat (#59): listar, obter, renomear, arquivar, excluir e restaurar.

- Só SQLAlchemy Core com parâmetros; o termo de busca tem os curingas do LIKE escapados.
- `atualizada_em` só muda com turno novo (gravado pelo /v1/chat): renomear, arquivar e
  excluir não reordenam a lista.
- Excluir é soft delete com `DESFAZER_S` para restaurar. Depois disso a conversa é apagada de
  vez na listagem seguinte (com mensagens e link, por cascade).
"""

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, exists, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.contract import AnswerResult
from irpf_ai.db.models import compartilhamentos, conversas, mensagens
from irpf_ai.db.sanitizacao import Sanitizer, sanitizar_json

DESFAZER_S = 30
TRECHO_CARACTERES = 120


@dataclass(frozen=True, slots=True)
class ConversaLinha:
    id: str
    titulo: str
    titulo_origem: str
    arquivada: bool
    compartilhada: bool
    criada_em: datetime
    atualizada_em: datetime
    trecho: str | None = None


@dataclass(frozen=True, slots=True)
class Cursor:
    atualizada_em: datetime
    id: str

    def codificar(self) -> str:
        dados = json.dumps({"t": self.atualizada_em.isoformat(), "id": self.id})
        return base64.urlsafe_b64encode(dados.encode()).decode().rstrip("=")

    @classmethod
    def decodificar(cls, texto: str) -> "Cursor":
        """ValueError se o cursor não veio desta API."""
        try:
            bruto = base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))
            dados = json.loads(bruto)
            return cls(atualizada_em=datetime.fromisoformat(dados["t"]), id=str(dados["id"]))
        except (binascii.Error, ValueError, KeyError, TypeError) as exc:
            msg = "cursor inválido"
            raise ValueError(msg) from exc


def _padrao_like(termo: str) -> str:
    escapado = termo.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escapado}%"


def trecho_em_volta(texto: str, termo: str, tamanho: int = TRECHO_CARACTERES) -> str | None:
    """~`tamanho` caracteres em volta da primeira ocorrência (sem diferenciar maiúsculas)."""
    posicao = texto.lower().find(termo.lower())
    if posicao < 0:
        return None
    folga = max((tamanho - len(termo)) // 2, 0)
    inicio = max(posicao - folga, 0)
    fim = min(posicao + len(termo) + folga, len(texto))
    trecho = " ".join(texto[inicio:fim].split())
    return ("…" if inicio > 0 else "") + trecho + ("…" if fim < len(texto) else "")


_COMPARTILHADA = exists().where(compartilhamentos.c.conversa_id == conversas.c.id)
_COLUNAS = (
    conversas.c.id,
    conversas.c.titulo,
    conversas.c.titulo_origem,
    conversas.c.arquivada,
    _COMPARTILHADA.label("compartilhada"),
    conversas.c.criada_em,
    conversas.c.atualizada_em,
)


def _linha(registro: Any, trecho: str | None = None) -> ConversaLinha:
    return ConversaLinha(
        id=registro.id,
        titulo=registro.titulo,
        titulo_origem=registro.titulo_origem,
        arquivada=registro.arquivada,
        compartilhada=bool(registro.compartilhada),
        criada_em=registro.criada_em,
        atualizada_em=registro.atualizada_em,
        trecho=trecho,
    )


async def listar(
    engine: AsyncEngine,
    *,
    arquivadas: bool,
    termo: str | None,
    limite: int,
    cursor: Cursor | None,
) -> tuple[list[ConversaLinha], Cursor | None]:
    """Página de conversas não excluídas, da mais recente para a mais antiga."""
    async with engine.begin() as conn:
        # As excluídas há mais de DESFAZER_S saem de vez (com mensagens e link).
        await conn.execute(
            delete(conversas).where(
                conversas.c.excluida_em < func.now() - timedelta(seconds=DESFAZER_S)
            )
        )
        consulta = select(*_COLUNAS).where(
            conversas.c.excluida_em.is_(None), conversas.c.arquivada.is_(arquivadas)
        )
        padrao = _padrao_like(termo) if termo else None
        if padrao is not None:
            no_conteudo = exists().where(
                mensagens.c.conversa_id == conversas.c.id,
                mensagens.c.conteudo.ilike(padrao, escape="\\"),
            )
            consulta = consulta.where(
                or_(conversas.c.titulo.ilike(padrao, escape="\\"), no_conteudo)
            )
        if cursor is not None:
            consulta = consulta.where(
                tuple_(conversas.c.atualizada_em, conversas.c.id)
                < tuple_(cursor.atualizada_em, cursor.id)
            )
        consulta = consulta.order_by(conversas.c.atualizada_em.desc(), conversas.c.id.desc()).limit(
            limite + 1
        )
        registros = list((await conn.execute(consulta)).all())

        trechos: dict[str, str] = {}
        if padrao is not None and termo and registros:
            ids = [r.id for r in registros[:limite]]
            achados = await conn.execute(
                select(mensagens.c.conversa_id, mensagens.c.conteudo)
                .where(
                    mensagens.c.conversa_id.in_(ids),
                    mensagens.c.conteudo.ilike(padrao, escape="\\"),
                )
                .order_by(mensagens.c.conversa_id, mensagens.c.id.desc())
            )
            for conversa_id, conteudo in achados:
                if conversa_id not in trechos and (t := trecho_em_volta(conteudo, termo)):
                    trechos[conversa_id] = t

    pagina = [_linha(r, trechos.get(r.id)) for r in registros[:limite]]
    proximo = None
    if len(registros) > limite:
        ultimo = pagina[-1]
        proximo = Cursor(atualizada_em=ultimo.atualizada_em, id=ultimo.id)
    return pagina, proximo


@dataclass(frozen=True, slots=True)
class ConversaCompleta:
    conversa: ConversaLinha
    mensagens: list[dict[str, Any]]
    compartilhamento: dict[str, Any] | None


async def obter(engine: AsyncEngine, conversa_id: str) -> ConversaCompleta | None:
    async with engine.connect() as conn:
        registro = (
            await conn.execute(
                select(*_COLUNAS).where(
                    conversas.c.id == conversa_id, conversas.c.excluida_em.is_(None)
                )
            )
        ).first()
        if registro is None:
            return None
        linhas = await conn.execute(
            select(mensagens).where(mensagens.c.conversa_id == conversa_id).order_by(mensagens.c.id)
        )
        link = (
            await conn.execute(
                select(compartilhamentos.c.token, compartilhamentos.c.criado_em).where(
                    compartilhamentos.c.conversa_id == conversa_id
                )
            )
        ).first()
    return ConversaCompleta(
        conversa=_linha(registro),
        mensagens=[dict(m._mapping) for m in linhas],
        compartilhamento=({"token": link.token, "criado_em": link.criado_em} if link else None),
    )


async def _devolver(conn: Any, conversa_id: str) -> ConversaLinha | None:
    registro = (await conn.execute(select(*_COLUNAS).where(conversas.c.id == conversa_id))).first()
    return _linha(registro) if registro else None


async def atualizar(
    engine: AsyncEngine, conversa_id: str, *, titulo: str | None, arquivada: bool | None
) -> ConversaLinha | None:
    """Renomear (vira titulo_origem='manual') e/ou arquivar. Não mexe em atualizada_em."""
    valores: dict[str, Any] = {}
    if titulo is not None:
        valores |= {"titulo": titulo, "titulo_origem": "manual"}
    if arquivada is not None:
        valores["arquivada"] = arquivada
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(conversas)
            .where(conversas.c.id == conversa_id, conversas.c.excluida_em.is_(None))
            .values(**valores)
        )
        if resultado.rowcount == 0:
            return None
        return await _devolver(conn, conversa_id)


async def excluir(engine: AsyncEngine, conversa_id: str) -> datetime | None:
    """Soft delete. Devolve `excluida_em` (ou None se não existe ou já estava excluída)."""
    async with engine.begin() as conn:
        registro = (
            await conn.execute(
                update(conversas)
                .where(conversas.c.id == conversa_id, conversas.c.excluida_em.is_(None))
                .values(excluida_em=func.now())
                .returning(conversas.c.excluida_em)
            )
        ).first()
    return registro.excluida_em if registro else None


async def restaurar(engine: AsyncEngine, conversa_id: str) -> ConversaLinha | None:
    """Desfaz a exclusão dentro de DESFAZER_S; depois disso, None (404)."""
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(conversas)
            .where(
                and_(
                    conversas.c.id == conversa_id,
                    conversas.c.excluida_em.is_not(None),
                    conversas.c.excluida_em >= func.now() - timedelta(seconds=DESFAZER_S),
                )
            )
            .values(excluida_em=None)
        )
        if resultado.rowcount == 0:
            return None
        return await _devolver(conn, conversa_id)


# ----------------------------------------------------------------- turnos do /v1/chat


class ConversaNaoEncontradaError(Exception):
    """conversation_id enviado que não existe (ou foi excluída)."""


class TurnoEmAndamentoError(Exception):
    """O mesmo turno_id ainda está sendo respondido noutro stream."""


@dataclass(frozen=True, slots=True)
class Abertura:
    numero: int  # posição deste turno na conversa (1 = primeiro)
    perguntas: list[str]  # perguntas da conversa até este turno, inclusive
    titulo: str
    titulo_origem: str
    resultado: dict[str, Any] | None  # turno já respondido (reenvio): o AnswerResult gravado


async def abrir_turno(
    engine: AsyncEngine,
    *,
    conversa_id: str,
    nova: bool,
    turno_id: str,
    pergunta: str,
    request_id: str,
    titulo_provisorio: str,
    pendente_vence_s: float,
) -> Abertura:
    """Grava a pergunta como `pendente` (ou reaproveita o turno, se for reenvio).

    A linha da conversa fica travada (FOR UPDATE) durante a abertura: turnos da mesma conversa
    não se atropelam. Um turno `pendente` há mais de `pendente_vence_s` (o servidor caiu no
    meio) pode ser retomado; antes disso, TurnoEmAndamentoError.
    """
    async with engine.begin() as conn:
        if nova:
            await conn.execute(
                insert(conversas)
                .values(id=conversa_id, titulo=titulo_provisorio, titulo_origem="provisorio")
                .on_conflict_do_nothing(index_elements=["id"])
            )
        conversa = (
            await conn.execute(
                select(conversas.c.titulo, conversas.c.titulo_origem)
                .where(conversas.c.id == conversa_id, conversas.c.excluida_em.is_(None))
                .with_for_update()
            )
        ).first()
        if conversa is None:
            raise ConversaNaoEncontradaError
        do_turno = and_(mensagens.c.conversa_id == conversa_id, mensagens.c.turno_id == turno_id)
        existente = (
            await conn.execute(
                select(
                    mensagens.c.estado,
                    (
                        mensagens.c.criada_em < func.now() - timedelta(seconds=pendente_vence_s)
                    ).label("vencido"),
                ).where(do_turno, mensagens.c.papel == "user")
            )
        ).first()
        resultado: dict[str, Any] | None = None
        if existente is None:
            await conn.execute(
                insert(mensagens).values(
                    conversa_id=conversa_id,
                    turno_id=turno_id,
                    papel="user",
                    conteudo=pergunta,
                    estado="pendente",
                    request_id=request_id,
                )
            )
            # Turno novo: a conversa sobe na lista.
            await conn.execute(
                update(conversas)
                .where(conversas.c.id == conversa_id)
                .values(atualizada_em=func.now())
            )
        elif existente.estado == "respondida":
            resultado = (
                await conn.execute(
                    select(mensagens.c.resultado).where(do_turno, mensagens.c.papel == "assistant")
                )
            ).scalar()
        elif existente.estado == "pendente" and not existente.vencido:
            raise TurnoEmAndamentoError
        else:  # erro, interrompida ou pendente vencida: responde de novo, sem duplicar
            await conn.execute(
                update(mensagens)
                .where(do_turno, mensagens.c.papel == "user")
                .values(
                    estado="pendente", erro_codigo=None, request_id=request_id, criada_em=func.now()
                )
            )
        perguntas_turnos = (
            await conn.execute(
                select(mensagens.c.turno_id, mensagens.c.conteudo)
                .where(mensagens.c.conversa_id == conversa_id, mensagens.c.papel == "user")
                .order_by(mensagens.c.id)
            )
        ).all()
    turnos = [t for t, _ in perguntas_turnos]
    numero = turnos.index(turno_id) + 1
    return Abertura(
        numero=numero,
        perguntas=[c for _, c in perguntas_turnos[:numero]],
        titulo=conversa.titulo,
        titulo_origem=conversa.titulo_origem,
        resultado=resultado,
    )


async def concluir_turno(
    engine: AsyncEngine,
    *,
    conversa_id: str,
    turno_id: str,
    estado: str,
    erro_codigo: str | None,
    resultado: dict[str, Any] | None,
    request_id: str,
) -> None:
    """Estado final da pergunta; com resultado (done), grava a resposta do assistant."""
    do_turno = and_(mensagens.c.conversa_id == conversa_id, mensagens.c.turno_id == turno_id)
    async with engine.begin() as conn:
        await conn.execute(
            update(mensagens)
            .where(do_turno, mensagens.c.papel == "user")
            .values(estado=estado, erro_codigo=erro_codigo)
        )
        if resultado is not None:
            valores = {
                "conteudo": resultado.get("answer", ""),
                "resultado": resultado,
                "request_id": request_id,
            }
            await conn.execute(
                insert(mensagens)
                .values(conversa_id=conversa_id, turno_id=turno_id, papel="assistant", **valores)
                .on_conflict_do_update(constraint="uq_mensagens_turno", set_=valores)
            )


async def gravar_titulo(engine: AsyncEngine, conversa_id: str, titulo: str, origem: str) -> bool:
    """Grava o título se ninguém renomeou (origem manual nunca é sobrescrita)."""
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(conversas)
            .where(conversas.c.id == conversa_id, conversas.c.titulo_origem != "manual")
            .values(titulo=titulo, titulo_origem=origem)
        )
    return bool(resultado.rowcount)


class PostgresConversas:
    """Gravação dos turnos do /v1/chat nas conversas, com o conteúdo sanitizado."""

    def __init__(
        self, engine: AsyncEngine, *, sanitize: Sanitizer, pendente_vence_s: float
    ) -> None:
        self._engine = engine
        self._sanitize = sanitize
        self._pendente_vence_s = pendente_vence_s

    async def abrir(
        self,
        *,
        conversa_id: str,
        nova: bool,
        turno_id: str,
        pergunta: str,
        request_id: str,
        titulo_provisorio: str,
    ) -> Abertura:
        return await abrir_turno(
            self._engine,
            conversa_id=conversa_id,
            nova=nova,
            turno_id=turno_id,
            pergunta=sanitizar_json(pergunta, self._sanitize),
            request_id=request_id,
            titulo_provisorio=sanitizar_json(titulo_provisorio, self._sanitize),
            pendente_vence_s=self._pendente_vence_s,
        )

    async def concluir(
        self,
        *,
        conversa_id: str,
        turno_id: str,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
        request_id: str,
    ) -> None:
        dump = (
            sanitizar_json(resultado.model_dump(mode="json"), self._sanitize)
            if resultado is not None
            else None
        )
        await concluir_turno(
            self._engine,
            conversa_id=conversa_id,
            turno_id=turno_id,
            estado=estado,
            erro_codigo=erro_codigo,
            resultado=dump,
            request_id=request_id,
        )

    async def gravar_titulo(self, conversa_id: str, titulo: str, origem: str) -> bool:
        return await gravar_titulo(
            self._engine, conversa_id, sanitizar_json(titulo, self._sanitize), origem
        )
