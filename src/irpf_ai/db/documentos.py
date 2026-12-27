"""Documentos recebidos pela ingestão (#5): um registro por arquivo, idempotente pelo hash.

O texto das páginas, a origem e os metadados chegam aqui já pseudonimizados (CPF vira
`<cpf:HEX64>`, o mesmo HMAC do `id_pseudonimo` da PessoaFisica no grafo) e sem U+0000.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from weakref import WeakKeyDictionary

from sqlalchemy import ColumnElement, and_, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.db.engine import conexoes
from irpf_ai.db.models import documento_paginas, documentos


class DocumentoEmOutroDossieError(Exception):
    """O mesmo arquivo (hash) já foi recebido para outro dossiê."""


@dataclass(frozen=True, slots=True)
class Pagina:
    numero: int
    texto: str
    confianca_ocr: float | None


@dataclass(frozen=True, slots=True)
class NovoDocumento:
    id: str  # usado só se o hash for novo
    hash_sha256: str
    dossie_id: str
    origem: str
    mime: str
    ano_calendario: int | None
    metadados: dict[str, Any]
    paginas: Sequence[Pagina]


@dataclass(frozen=True, slots=True)
class Registro:
    id: str
    novo: bool
    ano_calendario: int | None
    total_paginas: int
    mime: str


async def registrar(engine: AsyncEngine, doc: NovoDocumento) -> Registro:
    """Grava o documento e as páginas numa transação; reenvio do mesmo hash devolve o
    registro existente, sem regravar nada. Concorrência: o índice único do hash serializa.

    Levanta DocumentoEmOutroDossieError se o hash já pertence a outro dossiê.
    """
    async with engine.begin() as conn:
        inserido = (
            await conn.execute(
                pg_insert(documentos)
                .values(
                    id=doc.id,
                    hash_sha256=doc.hash_sha256,
                    dossie_id=doc.dossie_id,
                    origem=doc.origem,
                    mime=doc.mime,
                    ano_calendario=doc.ano_calendario,
                    metadados=doc.metadados,
                    total_paginas=len(doc.paginas),
                    extracao_status="aguardando_grafo",
                )
                .on_conflict_do_nothing(index_elements=["hash_sha256"])
                .returning(documentos.c.id)
            )
        ).first()
        if inserido is None:
            existente = (
                await conn.execute(
                    select(
                        documentos.c.id,
                        documentos.c.dossie_id,
                        documentos.c.ano_calendario,
                        documentos.c.total_paginas,
                        documentos.c.mime,
                    ).where(documentos.c.hash_sha256 == doc.hash_sha256)
                )
            ).one()
            if existente.dossie_id != doc.dossie_id:
                raise DocumentoEmOutroDossieError
            return Registro(
                id=existente.id,
                novo=False,
                ano_calendario=existente.ano_calendario,
                total_paginas=existente.total_paginas,
                mime=existente.mime,
            )
        await conn.execute(
            insert(documento_paginas),
            [
                {
                    "documento_id": doc.id,
                    "numero": p.numero,
                    "texto": p.texto,
                    "confianca_ocr": p.confianca_ocr,
                }
                for p in doc.paginas
            ],
        )
    return Registro(
        id=doc.id,
        novo=True,
        ano_calendario=doc.ano_calendario,
        total_paginas=len(doc.paginas),
        mime=doc.mime,
    )


async def liberar_para_extracao(engine: AsyncEngine, documento_id: str) -> None:
    """O grafo confirmou o nó: `aguardando_grafo` vira `pendente`. Qualquer outro estado
    (uma extração já em andamento ou concluída, num reenvio) fica como está."""
    async with engine.begin() as conn:
        await conn.execute(
            update(documentos)
            .where(
                documentos.c.id == documento_id,
                documentos.c.extracao_status == "aguardando_grafo",
            )
            .values(extracao_status="pendente", extracao_atualizada_em=func.now())
        )


async def descartar_reserva_incompativel(
    engine: AsyncEngine, hash_sha256: str, *, dono: str
) -> bool:
    """O grafo confirmou `dono` como o único dossiê do arquivo: apaga a reserva deste hash que
    seja de OUTRO dossiê e ainda esteja `aguardando_grafo` (nunca chegou ao grafo nem à fila).
    Reservas do próprio dono e extrações liberadas ficam. True se apagou."""
    async with engine.begin() as conn:
        resultado = await conn.execute(
            delete(documentos).where(
                documentos.c.hash_sha256 == hash_sha256,
                documentos.c.dossie_id != dono,
                documentos.c.extracao_status == "aguardando_grafo",
            )
        )
    return bool(resultado.rowcount)


async def descartar(engine: AsyncEngine, documento_id: str) -> None:
    """Desfaz um registro que o grafo recusou (documento de outro dossiê, descoberto entre a
    conferência e a escrita). Só se ainda não foi ao grafo; as páginas vão junto (cascade)."""
    async with engine.begin() as conn:
        await conn.execute(
            delete(documentos).where(
                documentos.c.id == documento_id,
                documentos.c.extracao_status == "aguardando_grafo",
            )
        )


# ------------------------------------------------- leitura para o Extrator (#91)

ExtracaoStatus = Literal["aguardando_grafo", "pendente", "em_andamento", "concluida", "erro"]


@dataclass(frozen=True, slots=True)
class DocumentoGravado:
    id: str
    hash_sha256: str
    dossie_id: str
    origem: str
    mime: str
    ano_calendario: int | None
    metadados: dict[str, Any]
    extracao_status: str
    recebido_em: datetime
    paginas: list[Pagina]  # em ordem de número


async def obter(engine: AsyncEngine, documento_id: str) -> DocumentoGravado | None:
    """O documento com as páginas (texto já pseudonimizado), ou None."""
    async with engine.connect() as conn:
        linha = (
            await conn.execute(select(documentos).where(documentos.c.id == documento_id))
        ).first()
        if linha is None:
            return None
        paginas = await conn.execute(
            select(
                documento_paginas.c.numero,
                documento_paginas.c.texto,
                documento_paginas.c.confianca_ocr,
            )
            .where(documento_paginas.c.documento_id == documento_id)
            .order_by(documento_paginas.c.numero)
        )
        return DocumentoGravado(
            id=linha.id,
            hash_sha256=linha.hash_sha256,
            dossie_id=linha.dossie_id,
            origem=linha.origem,
            mime=linha.mime,
            ano_calendario=linha.ano_calendario,
            metadados=dict(linha.metadados),
            extracao_status=linha.extracao_status,
            recebido_em=linha.recebido_em,
            paginas=[Pagina(p.numero, p.texto, p.confianca_ocr) for p in paginas],
        )


@dataclass(frozen=True, slots=True)
class Reserva:
    """Uma tentativa de extração. O instante distingue esta tentativa de outra do mesmo
    documento: depois de vencida e retomada, a reserva antiga não vale mais."""

    id: str
    reservado_em: datetime


class ReservaPerdidaError(RuntimeError):
    """O documento já é de outra tentativa (ou saiu da fila): esta não grava nem marca nada."""


class PoolInsuficienteError(RuntimeError):
    """O pool não comporta uma posse e mais uma conexão para o trabalho dentro dela."""

    def __init__(self) -> None:
        super().__init__(
            "a extração precisa de ao menos 2 conexões com o Postgres "
            "(POSTGRES_POOL_SIZE + POSTGRES_MAX_OVERFLOW)"
        )


async def reservar_pendentes(
    engine: AsyncEngine, limite: int = 20, *, dossie: str | None = None
) -> list[Reserva]:
    """Passa até `limite` pendentes (os mais antigos) para `em_andamento` e devolve as reservas.
    Com `dossie`, só os desse dossiê (a orquestração por dossiê, #169).

    FOR UPDATE SKIP LOCKED: dois extratores ao mesmo tempo nunca reservam o mesmo documento.
    Levanta `PoolInsuficienteError`, sem reservar nada, se o pool não comporta a `posse`.
    """
    _teto_de_posses(engine)
    async with engine.begin() as conn:
        filtro = documentos.c.extracao_status == "pendente"
        if dossie is not None:
            filtro = filtro & (documentos.c.dossie_id == dossie)
        escolhidos = (
            select(documentos.c.id)
            .where(filtro)
            .order_by(documentos.c.recebido_em, documentos.c.id)
            .limit(limite)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        reservados = await conn.execute(
            update(documentos)
            .where(documentos.c.id.in_(escolhidos))
            .values(extracao_status="em_andamento", extracao_atualizada_em=func.now())
            .returning(
                documentos.c.id, documentos.c.recebido_em, documentos.c.extracao_atualizada_em
            )
        )
        return [
            Reserva(r.id, r.extracao_atualizada_em)
            for r in sorted(reservados, key=lambda r: (r.recebido_em, r.id))
        ]


# Cada documento em processamento usa até duas conexões: a da posse, do começo ao fim, e a do
# trabalho (leituras, Classificador e marcação). Sem teto por engine, uma rajada de chamadas
# ficaria com o pool inteiro só para as posses e nenhuma terminaria.
POSSES_SIMULTANEAS = 4
# Uma chamada pendurada (ou uma máquina que caiu sem fechar a conexão) solta a trava neste prazo.
POSSE_OCIOSA_S = 15 * 60
_vagas: WeakKeyDictionary[AsyncEngine, asyncio.Semaphore] = WeakKeyDictionary()


def _teto_de_posses(engine: AsyncEngine) -> int:
    """No máximo metade do pool: assim o trabalho de cada posse sempre tem a sua conexão."""
    teto = min(POSSES_SIMULTANEAS, conexoes(engine) // 2)
    if teto == 0:
        raise PoolInsuficienteError
    return teto


def _vaga(engine: AsyncEngine) -> asyncio.Semaphore:
    return _vagas.setdefault(engine, asyncio.Semaphore(_teto_de_posses(engine)))


def _trava(documento_id: str) -> ColumnElement[bool]:
    """Tenta a trava do documento em processamento, sem esperar. Dura até o fim da transação."""
    return func.pg_try_advisory_xact_lock(func.hashtextextended(f"extracao:{documento_id}", 0))


def _da_tentativa(reserva: Reserva) -> ColumnElement[bool]:
    return and_(
        documentos.c.id == reserva.id,
        documentos.c.extracao_status == "em_andamento",
        documentos.c.extracao_atualizada_em == reserva.reservado_em,
    )


@asynccontextmanager
async def posse(
    engine: AsyncEngine, reserva: Reserva
) -> AsyncIterator[Callable[[], Awaitable[None]]]:
    """A posse do documento enquanto esta tentativa o processa. Entrega a conferência, para
    repetir antes de cada escrita no grafo; ela (e a entrada) levanta `ReservaPerdidaError` se
    o documento já é de outra tentativa ou se a trava caiu.

    É uma trava numa transação própria: por mais lenta que seja a chamada, o documento dela não
    volta à fila (`devolver_abandonados`), e se o processo morrer a trava cai sozinha."""
    async with _vaga(engine), engine.connect() as conn:
        prazo = func.set_config(
            "idle_in_transaction_session_timeout", str(POSSE_OCIOSA_S * 1000), True
        )
        travado = await conn.scalar(select(_trava(reserva.id), prazo))

        async def conferir() -> None:
            try:
                minha = travado and await conn.scalar(
                    select(func.count()).select_from(documentos).where(_da_tentativa(reserva))
                )
            except DBAPIError as erro:  # a conexão caiu, e a trava com ela
                raise ReservaPerdidaError(reserva.id) from erro
            if not minha:
                raise ReservaPerdidaError(reserva.id)

        await conferir()
        try:
            yield conferir
        finally:
            with suppress(Exception):  # nada a desfazer; se a conexão caiu, a trava já caiu
                await conn.rollback()


async def devolver_abandonados(engine: AsyncEngine, dossie: str, vence_s: int) -> int:
    """Devolve à fila os documentos do dossiê `em_andamento` há mais de `vence_s` segundos que
    ninguém está processando (a trava da `posse` está livre): quem os reservou morreu no meio ou
    não conseguiu marcar o resultado. Devolve quantos foram."""
    async with engine.begin() as conn:
        vencidos = await conn.scalars(
            select(documentos.c.id)
            .where(
                documentos.c.dossie_id == dossie,
                documentos.c.extracao_status == "em_andamento",
                documentos.c.extracao_atualizada_em < func.now() - timedelta(seconds=vence_s),
            )
            .with_for_update(skip_locked=True)
        )
        livres = [i for i in vencidos if await conn.scalar(select(_trava(i)))]
        if livres:
            await conn.execute(
                update(documentos)
                .where(documentos.c.id.in_(livres))
                .values(extracao_status="pendente", extracao_atualizada_em=func.now())
            )
    return len(livres)


async def situacao_extracao(engine: AsyncEngine, dossie: str) -> dict[str, str]:
    """O estado de cada documento do dossiê na fila, pelo hash (a chave dele no grafo)."""
    async with engine.connect() as conn:
        linhas = await conn.execute(
            select(documentos.c.hash_sha256, documentos.c.extracao_status).where(
                documentos.c.dossie_id == dossie
            )
        )
        return {str(hash_sha256): str(status) for hash_sha256, status in linhas}


async def marcar_extracao(
    engine: AsyncEngine,
    documento_id: str,
    status: ExtracaoStatus,
    *,
    reserva: Reserva | None = None,
) -> bool:
    """Grava o estado da extração (`pendente` devolve o documento à fila). False se não existe.
    Com `reserva`, só marca se o documento ainda é dessa tentativa."""
    alvo = documentos.c.id == documento_id
    if reserva is not None:
        alvo = and_(alvo, _da_tentativa(reserva))
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(documentos)
            .where(alvo)
            .values(extracao_status=status, extracao_atualizada_em=func.now())
        )
    return bool(resultado.rowcount)
