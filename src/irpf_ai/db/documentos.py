"""Documentos recebidos pela ingestão (#5): um registro por arquivo, idempotente pelo hash.

O texto das páginas, a origem e os metadados chegam aqui já pseudonimizados (CPF vira
`<cpf:HEX64>`, o mesmo HMAC do `id_pseudonimo` da PessoaFisica no grafo) e sem U+0000.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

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


async def reservar_pendentes(
    engine: AsyncEngine, limite: int = 20, *, dossie: str | None = None
) -> list[str]:
    """Passa até `limite` pendentes (os mais antigos) para `em_andamento` e devolve os ids.
    Com `dossie`, só os desse dossiê (a orquestração por dossiê, #169).

    FOR UPDATE SKIP LOCKED: dois extratores ao mesmo tempo nunca reservam o mesmo documento.
    """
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
            .returning(documentos.c.id, documentos.c.recebido_em)
        )
        return [r.id for r in sorted(reservados, key=lambda r: (r.recebido_em, r.id))]


async def devolver_abandonados(engine: AsyncEngine, dossie: str, vence_s: int) -> int:
    """Devolve à fila os documentos do dossiê `em_andamento` há mais de `vence_s` segundos: quem
    os reservou morreu no meio ou não conseguiu marcar o resultado. Devolve quantos foram."""
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(documentos)
            .where(
                documentos.c.dossie_id == dossie,
                documentos.c.extracao_status == "em_andamento",
                documentos.c.extracao_atualizada_em < func.now() - timedelta(seconds=vence_s),
            )
            .values(extracao_status="pendente", extracao_atualizada_em=func.now())
        )
    return int(resultado.rowcount)


async def contar_extracao(engine: AsyncEngine, dossie: str) -> dict[str, int]:
    """Quantos documentos do dossiê há em cada estado da fila (sem PII: só contagens)."""
    async with engine.connect() as conn:
        linhas = await conn.execute(
            select(documentos.c.extracao_status, func.count())
            .where(documentos.c.dossie_id == dossie)
            .group_by(documentos.c.extracao_status)
        )
        return {str(status): int(n) for status, n in linhas}


async def marcar_extracao(engine: AsyncEngine, documento_id: str, status: ExtracaoStatus) -> bool:
    """Grava o estado da extração (`pendente` devolve o documento à fila). False se não existe."""
    async with engine.begin() as conn:
        resultado = await conn.execute(
            update(documentos)
            .where(documentos.c.id == documento_id)
            .values(extracao_status=status, extracao_atualizada_em=func.now())
        )
    return bool(resultado.rowcount)
