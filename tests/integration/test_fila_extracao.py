"""A fila da extração num Postgres real: reserva, posse e retomada (#169, revisão do #217)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.core.config import Settings
from irpf_ai.db import documentos, migrate
from irpf_ai.db.engine import create_db_engine

pytestmark = pytest.mark.integration

DOSSIE = "SINT-CT-T-FILA"


@pytest.fixture
def banco(postgres_isolado: Settings) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado


@pytest.fixture
async def engine(banco: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_db_engine(banco)
    yield engine
    await engine.dispose()


async def _reservado(engine: AsyncEngine) -> documentos.Reserva:
    """Um documento do dossiê na fila, já reservado."""
    novo = documentos.NovoDocumento(
        id=uuid.uuid4().hex, hash_sha256=uuid.uuid4().hex * 2, dossie_id=DOSSIE,
        origem="teste/sintetico", mime="application/pdf", ano_calendario=2025, metadados={},
        paginas=[documentos.Pagina(1, "texto sintetico", None)],
    )  # fmt: skip
    await documentos.registrar(engine, novo)
    await documentos.liberar_para_extracao(engine, novo.id)
    [reserva] = await documentos.reservar_pendentes(engine, dossie=DOSSIE)
    assert reserva.id == novo.id
    return reserva


async def _status(engine: AsyncEngine) -> list[str]:
    return list((await documentos.situacao_extracao(engine, DOSSIE)).values())


async def test_marcacao_so_vale_para_a_tentativa_que_tem_o_documento(engine: AsyncEngine) -> None:
    antiga = await _reservado(engine)
    assert await documentos.devolver_abandonados(engine, DOSSIE, 0) == 1
    [nova] = await documentos.reservar_pendentes(engine, dossie=DOSSIE)
    assert (nova.id, nova == antiga) == (antiga.id, False)

    async def marcar(reserva: documentos.Reserva, status: documentos.ExtracaoStatus) -> bool:
        return await documentos.marcar_extracao(engine, reserva.id, status, reserva=reserva)

    assert not await marcar(antiga, "erro")  # a nova ainda está em andamento
    assert await _status(engine) == ["em_andamento"]
    assert await marcar(nova, "concluida")
    assert not await marcar(antiga, "erro")
    assert await _status(engine) == ["concluida"]
    with pytest.raises(documentos.ReservaPerdidaError):
        async with documentos.posse(engine, antiga):
            pytest.fail("entrou com a reserva antiga")


async def test_documento_em_posse_nao_volta_a_fila_por_mais_que_demore(
    engine: AsyncEngine,
) -> None:
    reserva = await _reservado(engine)
    async with documentos.posse(engine, reserva) as conferir:
        assert await documentos.devolver_abandonados(engine, DOSSIE, 0) == 0
        with pytest.raises(documentos.ReservaPerdidaError):  # nem a mesma reserva entra duas vezes
            async with documentos.posse(engine, reserva):
                pytest.fail("duas posses do mesmo documento")
        await conferir()  # continua desta tentativa
    assert await documentos.devolver_abandonados(engine, DOSSIE, 0) == 1  # ninguém mais o tem


async def test_chamada_cancelada_solta_a_posse(engine: AsyncEngine) -> None:
    reserva = await _reservado(engine)
    dentro = asyncio.Event()

    async def segurar() -> None:
        async with documentos.posse(engine, reserva):
            dentro.set()
            await asyncio.Event().wait()

    chamada = asyncio.create_task(segurar())
    await dentro.wait()
    chamada.cancel()
    await asyncio.wait([chamada])
    assert await documentos.devolver_abandonados(engine, DOSSIE, 0) == 1


async def test_chamada_pendurada_perde_a_posse_no_prazo(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uma escrita que nunca volta não prende o documento para sempre: o Postgres encerra a
    transação ociosa e a trava cai. Quem a perdeu descobre na conferência seguinte."""
    monkeypatch.setattr(documentos, "POSSE_OCIOSA_S", 1)
    reserva = await _reservado(engine)
    async with documentos.posse(engine, reserva) as conferir:
        await asyncio.sleep(2)
        assert await documentos.devolver_abandonados(engine, DOSSIE, 0) == 1
        with pytest.raises(documentos.ReservaPerdidaError):
            await conferir()
    assert await _status(engine) == ["pendente"]  # e a saída não falhou
