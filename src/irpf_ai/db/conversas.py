"""Conversas da interface de chat (#59): listar, obter, renomear, arquivar, excluir e restaurar.

- Só SQLAlchemy Core com parâmetros; o termo de busca tem os curingas do LIKE escapados.
- A busca compara o termo e o texto gravado na MESMA forma, NFKC, dos dois lados (#265): o termo
  chega normalizado da rota, e o banco normaliza a coluna na hora da comparação. "art. 1º" acha
  "art. 1º" e "art. 1o" (gravado antes do #257), e vice-versa; o texto gravado fica como veio.
- `atualizada_em` só muda com turno novo (gravado pelo /v1/chat): renomear, arquivar e
  excluir não reordenam a lista.
- Toda consulta leva o dono (#201): a conversa de outra conta é tratada como inexistente, também
  para o admin. Só o link público, pelo token, não tem dono.
- Excluir é soft delete com `DESFAZER_S` para restaurar. Depois disso a conversa é apagada de
  vez na listagem seguinte (com mensagens e link, por cascade).
"""

import base64
import binascii
import json
import secrets
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    and_,
    case,
    delete,
    exists,
    func,
    literal_column,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.contract import AnswerResult
from irpf_ai.core.security import normalizada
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


def _nfkc(coluna: Any) -> Any:
    """A coluna em NFKC, no banco: `pg_catalog.normalize(coluna, 'NFKC')` (sem o esquema,
    `normalize` é sintaxe especial e só aceita a forma como palavra-chave)."""
    return func.pg_catalog.normalize(coluna, literal_column("'NFKC'"))


def _forma_de_busca(texto: str) -> tuple[str, list[tuple[int, int]]]:
    """NFKC e minúsculas, unidade a unidade (o caractere com as marcas que o seguem), e o trecho
    do original de onde veio cada caractere: a posição achada na forma de busca volta ao texto
    como foi gravado."""
    partes: list[str] = []
    mapa: list[tuple[int, int]] = []
    i, n = 0, len(texto)
    while i < n:
        j = i + 1
        while j < n and unicodedata.combining(texto[j]):
            j += 1
        lido = unicodedata.normalize("NFKC", texto[i:j]).lower()
        partes.append(lido)
        mapa += [(i, j)] * len(lido)
        i = j
    return "".join(partes), mapa


def trecho_em_volta(texto: str, termo: str, tamanho: int = TRECHO_CARACTERES) -> str | None:
    """~`tamanho` caracteres do texto gravado em volta da primeira ocorrência do termo, as duas
    na forma NFKC e sem diferenciar maiúsculas, como na consulta (#265): o trecho sai como foi
    gravado, com "1º", "nº" e "m²"."""
    procurado = unicodedata.normalize("NFKC", termo).lower()
    forma, mapa = _forma_de_busca(texto)
    posicao = forma.find(procurado) if procurado else -1
    if posicao < 0:
        return None
    de, ate = mapa[posicao][0], mapa[posicao + len(procurado) - 1][1]
    folga = max((tamanho - (ate - de)) // 2, 0)
    inicio = max(de - folga, 0)
    fim = min(ate + folga, len(texto))
    trecho = " ".join(texto[inicio:fim].split())
    return ("…" if inicio > 0 else "") + trecho + ("…" if fim < len(texto) else "")


def _do_dono(dono_id: str | None) -> Any:
    """A conversa é desta conta. None (o playground, sem conta) vê só as que não têm dono."""
    return conversas.c.dono_id.is_not_distinct_from(dono_id)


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
    dono_id: str | None,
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
            _do_dono(dono_id),
            conversas.c.excluida_em.is_(None),
            conversas.c.arquivada.is_(arquivadas),
        )
        padrao = _padrao_like(termo) if termo else None
        if padrao is not None:
            no_conteudo = exists().where(
                mensagens.c.conversa_id == conversas.c.id,
                _nfkc(mensagens.c.conteudo).ilike(padrao, escape="\\"),
            )
            consulta = consulta.where(
                or_(_nfkc(conversas.c.titulo).ilike(padrao, escape="\\"), no_conteudo)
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
                    _nfkc(mensagens.c.conteudo).ilike(padrao, escape="\\"),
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


async def obter(
    engine: AsyncEngine, conversa_id: str, *, dono_id: str | None
) -> ConversaCompleta | None:
    async with engine.connect() as conn:
        registro = (
            await conn.execute(
                select(*_COLUNAS).where(
                    conversas.c.id == conversa_id,
                    _do_dono(dono_id),
                    conversas.c.excluida_em.is_(None),
                )
            )
        ).first()
        if registro is None:
            return None
        linhas = await conn.execute(
            select(mensagens).where(mensagens.c.conversa_id == conversa_id).order_by(*POR_TURNO)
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
    engine: AsyncEngine,
    conversa_id: str,
    *,
    dono_id: str | None,
    titulo: str | None,
    arquivada: bool | None,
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
            .where(
                conversas.c.id == conversa_id,
                _do_dono(dono_id),
                conversas.c.excluida_em.is_(None),
            )
            .values(**valores)
        )
        if resultado.rowcount == 0:
            return None
        return await _devolver(conn, conversa_id)


async def excluir(engine: AsyncEngine, conversa_id: str, *, dono_id: str | None) -> datetime | None:
    """Soft delete. Devolve `excluida_em` (ou None se não existe ou já estava excluída)."""
    async with engine.begin() as conn:
        registro = (
            await conn.execute(
                update(conversas)
                .where(
                    conversas.c.id == conversa_id,
                    _do_dono(dono_id),
                    conversas.c.excluida_em.is_(None),
                )
                .values(excluida_em=func.now())
                .returning(conversas.c.excluida_em)
            )
        ).first()
    return registro.excluida_em if registro else None


async def restaurar(
    engine: AsyncEngine, conversa_id: str, *, dono_id: str | None
) -> ConversaLinha | None:
    """Desfaz a exclusão dentro de DESFAZER_S; depois disso, None (404)."""
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(conversas)
            .where(
                and_(
                    conversas.c.id == conversa_id,
                    _do_dono(dono_id),
                    conversas.c.excluida_em.is_not(None),
                    conversas.c.excluida_em >= func.now() - timedelta(seconds=DESFAZER_S),
                )
            )
            .values(excluida_em=None)
        )
        if resultado.rowcount == 0:
            return None
        return await _devolver(conn, conversa_id)


# A leitura da conversa (e o retrato do link público) vai por TURNO (#182): os turnos pela ordem
# da pergunta (o menor id do turno é sempre o da pergunta: a resposta é gravada depois) e, dentro
# do turno, a pergunta seguida da resposta. Com duas abas, a resposta de um turno retomado sai
# depois da sua pergunta, não depois do turno que respondeu antes. A retentativa reaproveita a
# linha da pergunta, então fica no lugar.
POR_TURNO = (
    func.min(mensagens.c.id).over(partition_by=mensagens.c.turno_id),
    case((mensagens.c.papel == "user", 0), else_=1),
    mensagens.c.id,
)


# ----------------------------------------------------------------- turnos do /v1/chat


class ConversaNaoEncontradaError(Exception):
    """conversation_id enviado que não existe (ou foi excluída)."""


class TurnoEmAndamentoError(Exception):
    """O mesmo turno_id ainda está sendo respondido noutro stream."""


class TurnoDivergenteError(Exception):
    """O turno_id já existe com outra pergunta: reenvio só vale para a mesma pergunta."""


class ConversaExistenteError(Exception):
    """Id de conversa nova (gerado pelo cliente, #141) que já existe com outro turno inicial."""


@dataclass(frozen=True, slots=True)
class Abertura:
    numero: int  # posição deste turno na conversa (1 = primeiro)
    perguntas: list[str]  # perguntas da conversa até este turno, inclusive
    titulo: str
    titulo_origem: str
    resultado: dict[str, Any] | None  # turno já respondido (reenvio): o AnswerResult gravado
    tentativa: str | None = None  # a que pode concluir o turno (None no reenvio respondido)


async def abrir_turno(
    engine: AsyncEngine,
    *,
    conversa_id: str,
    dono_id: str | None,
    nova: bool,
    turno_id: str,
    pergunta: str,
    request_id: str,
    titulo_provisorio: str,
    pendente_vence_s: float,
    exigir_turno_inicial: bool = False,
) -> Abertura:
    """Grava a pergunta como `pendente` (ou reaproveita o turno, se for reenvio).

    A conversa de outro dono é tratada como inexistente, também com `nova` (#201).

    `nova` cria a conversa se ela ainda não existe. Com `exigir_turno_inicial` (id gerado pelo
    cliente na primeira pergunta, #141), uma conversa que JÁ existia só é aceita se o turno
    inicial dela for este `turno_id`: é o reenvio da primeira pergunta (a rede caiu antes dos
    cabeçalhos). Com outro turno inicial, ConversaExistenteError.

    A linha da conversa fica travada (FOR UPDATE) durante a abertura: turnos da mesma conversa
    não se atropelam. Um turno `pendente` há mais de `pendente_vence_s` (o servidor caiu no
    meio) pode ser retomado; antes disso, TurnoEmAndamentoError. O reenvio precisa trazer a
    mesma pergunta (comparada já sanitizada, sob o lock); outra dá TurnoDivergenteError.

    Cada abertura que vai ao agente recebe uma `tentativa` nova: só ela conclui o turno, e uma
    tentativa vencida que termina depois da retomada não sobrescreve nada.
    """
    async with engine.begin() as conn:
        criada = False
        if nova:
            criada = (
                await conn.execute(
                    insert(conversas)
                    .values(
                        id=conversa_id,
                        dono_id=dono_id,
                        titulo=titulo_provisorio,
                        titulo_origem="provisorio",
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                    .returning(conversas.c.id)
                )
            ).first() is not None
        conversa = (
            await conn.execute(
                select(conversas.c.titulo, conversas.c.titulo_origem)
                .where(
                    conversas.c.id == conversa_id,
                    _do_dono(dono_id),
                    conversas.c.excluida_em.is_(None),
                )
                .with_for_update()
            )
        ).first()
        if conversa is None:
            raise ConversaNaoEncontradaError
        if exigir_turno_inicial and not criada:
            inicial = (
                await conn.execute(
                    select(mensagens.c.turno_id)
                    .where(mensagens.c.conversa_id == conversa_id, mensagens.c.papel == "user")
                    .order_by(mensagens.c.id)
                    .limit(1)
                )
            ).scalar()
            if inicial != turno_id:
                raise ConversaExistenteError
        do_turno = and_(mensagens.c.conversa_id == conversa_id, mensagens.c.turno_id == turno_id)
        existente = (
            await conn.execute(
                select(
                    mensagens.c.estado,
                    mensagens.c.conteudo,
                    (
                        mensagens.c.criada_em < func.now() - timedelta(seconds=pendente_vence_s)
                    ).label("vencido"),
                ).where(do_turno, mensagens.c.papel == "user")
            )
        ).first()
        resultado: dict[str, Any] | None = None
        tentativa: str | None = uuid.uuid4().hex
        # A comparação tolera a forma: o turno aberto antes da #265 (pergunta gravada
        # normalizada) e reenviado depois (como veio) é o mesmo turno.
        if existente is not None and normalizada(existente.conteudo) != normalizada(pergunta):
            raise TurnoDivergenteError
        if existente is None:
            await conn.execute(
                insert(mensagens).values(
                    conversa_id=conversa_id,
                    turno_id=turno_id,
                    papel="user",
                    conteudo=pergunta,
                    estado="pendente",
                    request_id=request_id,
                    tentativa=tentativa,
                )
            )
            # Turno novo: a conversa sobe na lista.
            await conn.execute(
                update(conversas)
                .where(conversas.c.id == conversa_id)
                .values(atualizada_em=func.now())
            )
        elif existente.estado == "respondida":
            tentativa = None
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
                    estado="pendente",
                    erro_codigo=None,
                    request_id=request_id,
                    tentativa=tentativa,
                    criada_em=func.now(),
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
        tentativa=tentativa,
    )


async def concluir_turno(
    engine: AsyncEngine,
    *,
    conversa_id: str,
    turno_id: str,
    tentativa: str,
    estado: str,
    erro_codigo: str | None,
    resultado: dict[str, Any] | None,
    request_id: str,
) -> bool:
    """Estado final da pergunta; com resultado (done), grava a resposta do assistant.

    Só a tentativa corrente, com o turno ainda pendente, conclui: devolve False (e não grava
    nada) se outra tentativa retomou o turno ou se ele já foi concluído.
    """
    do_turno = and_(mensagens.c.conversa_id == conversa_id, mensagens.c.turno_id == turno_id)
    async with engine.begin() as conn:
        venceu = await conn.execute(
            update(mensagens)
            .where(
                do_turno,
                mensagens.c.papel == "user",
                mensagens.c.estado == "pendente",
                mensagens.c.tentativa == tentativa,
            )
            .values(estado=estado, erro_codigo=erro_codigo)
        )
        if not venceu.rowcount:
            return False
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
    return True


async def gravar_titulo(
    engine: AsyncEngine,
    conversa_id: str,
    titulo: str,
    origem: str,
    *,
    turno: int,
    dono_id: str | None,
) -> bool:
    """Grava o título gerado no `turno` se ninguém renomeou (manual nunca é sobrescrito) e se
    nenhum turno posterior já gravou o dele: uma geração atrasada do 1º turno não substitui
    a do 3º."""
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(conversas)
            .where(
                conversas.c.id == conversa_id,
                _do_dono(dono_id),
                conversas.c.titulo_origem != "manual",
                or_(conversas.c.titulo_turno.is_(None), conversas.c.titulo_turno <= turno),
            )
            .values(titulo=titulo, titulo_origem=origem, titulo_turno=turno)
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
        exigir_turno_inicial: bool = False,
        dono_id: str | None = None,
    ) -> Abertura:
        return await abrir_turno(
            self._engine,
            conversa_id=conversa_id,
            dono_id=dono_id,
            nova=nova,
            exigir_turno_inicial=exigir_turno_inicial,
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
        tentativa: str,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
        request_id: str,
    ) -> bool:
        dump = (
            sanitizar_json(resultado.model_dump(mode="json"), self._sanitize)
            if resultado is not None
            else None
        )
        return await concluir_turno(
            self._engine,
            conversa_id=conversa_id,
            turno_id=turno_id,
            tentativa=tentativa,
            estado=estado,
            erro_codigo=erro_codigo,
            resultado=dump,
            request_id=request_id,
        )

    async def gravar_titulo(
        self,
        conversa_id: str,
        titulo: str,
        origem: str,
        *,
        turno: int,
        dono_id: str | None = None,
    ) -> bool:
        return await gravar_titulo(
            self._engine,
            conversa_id,
            sanitizar_json(titulo, self._sanitize),
            origem,
            turno=turno,
            dono_id=dono_id,
        )


# ----------------------------------------------------------------- compartilhamento (#59)

# Monta o snapshot público a partir do título e das mensagens (a política de texto público
# fica em `irpf_ai.api.publico`; o repositório não decide o que é seguro mostrar).
MontarSnapshot = Callable[[str, list[dict[str, Any]]], dict[str, Any]]
# Passa o snapshot GRAVADO pela máscara vigente na leitura, com as perguntas da conversa (#194):
# o gravado não muda, e o link antigo não sai com o vazamento de uma máscara já corrigida.
ProjetarSnapshot = Callable[[dict[str, Any], list[str]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class Link:
    token: str
    criado_em: datetime


async def compartilhar(
    engine: AsyncEngine, conversa_id: str, montar: MontarSnapshot, *, dono_id: str | None
) -> Link | None:
    """Um link ativo por conversa: devolve o existente ou cria um com o snapshot CONGELADO
    agora (mensagens novas não aparecem; para atualizar, revogar e compartilhar de novo)."""
    async with engine.begin() as conn:
        conversa = (
            await conn.execute(
                select(conversas.c.titulo)
                .where(
                    conversas.c.id == conversa_id,
                    _do_dono(dono_id),
                    conversas.c.excluida_em.is_(None),
                )
                .with_for_update()
            )
        ).first()
        if conversa is None:
            return None
        existente = (
            await conn.execute(
                select(compartilhamentos.c.token, compartilhamentos.c.criado_em).where(
                    compartilhamentos.c.conversa_id == conversa_id
                )
            )
        ).first()
        if existente is not None:
            return Link(token=existente.token, criado_em=existente.criado_em)
        linhas = await conn.execute(
            select(
                mensagens.c.papel,
                mensagens.c.conteudo,
                mensagens.c.criada_em,
                mensagens.c.resultado,
            )
            .where(mensagens.c.conversa_id == conversa_id)
            .where(or_(mensagens.c.papel == "assistant", mensagens.c.estado == "respondida"))
            .order_by(*POR_TURNO)
        )
        snapshot = montar(conversa.titulo, [dict(m._mapping) for m in linhas])
        criado = (
            await conn.execute(
                insert(compartilhamentos)
                .values(token=secrets.token_urlsafe(32), conversa_id=conversa_id, snapshot=snapshot)
                .returning(compartilhamentos.c.token, compartilhamentos.c.criado_em)
            )
        ).one()
    return Link(token=criado.token, criado_em=criado.criado_em)


async def revogar(engine: AsyncEngine, conversa_id: str, *, dono_id: str | None) -> bool:
    """Apaga o link (idempotente). False se a conversa não existe ou foi excluída."""
    async with engine.begin() as conn:
        existe = (
            await conn.execute(
                select(conversas.c.id).where(
                    conversas.c.id == conversa_id,
                    _do_dono(dono_id),
                    conversas.c.excluida_em.is_(None),
                )
            )
        ).first()
        if existe is None:
            return False
        await conn.execute(
            delete(compartilhamentos).where(compartilhamentos.c.conversa_id == conversa_id)
        )
    return True


async def obter_compartilhado(
    engine: AsyncEngine, token: str, projetar: ProjetarSnapshot
) -> dict[str, Any] | None:
    """Snapshot do link passado por `projetar` (a máscara vigente), ou None se não existe, foi
    revogado ou a conversa foi excluída. As perguntas vão TODAS (qualquer estado, também as
    feitas depois do link): mais ecos de nome só podem mascarar mais."""
    async with engine.connect() as conn:
        registro = (
            await conn.execute(
                select(
                    compartilhamentos.c.snapshot,
                    compartilhamentos.c.criado_em,
                    compartilhamentos.c.conversa_id,
                )
                .join(conversas, conversas.c.id == compartilhamentos.c.conversa_id)
                .where(compartilhamentos.c.token == token, conversas.c.excluida_em.is_(None))
            )
        ).first()
        if registro is None:
            return None
        perguntas = (
            await conn.execute(
                select(mensagens.c.conteudo)
                .where(mensagens.c.conversa_id == registro.conversa_id, mensagens.c.papel == "user")
                .order_by(*POR_TURNO)
            )
        ).scalars()
        perguntas_da_conversa = [str(p) for p in perguntas]
    # Fora da conexão: a projeção pode consultar o grafo (#267).
    snapshot = await projetar(dict(registro.snapshot), perguntas_da_conversa)
    snapshot["compartilhado_em"] = registro.criado_em
    return snapshot
