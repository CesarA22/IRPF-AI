"""A fila da extração num Postgres real: reserva, posse e retomada (#169, revisão do #217)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from irpf_ai.agents.classificador.gravacao import gancho
from irpf_ai.core.config import Settings
from irpf_ai.db import documentos, migrate
from irpf_ai.db.engine import create_db_engine
from irpf_ai.pipelines import extrator_processar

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


async def _pendente(engine: AsyncEngine) -> str:
    """Um documento do dossiê na fila. Devolve o id."""
    novo = documentos.NovoDocumento(
        id=uuid.uuid4().hex, hash_sha256=uuid.uuid4().hex * 2, dossie_id=DOSSIE,
        origem="teste/sintetico", mime="application/pdf", ano_calendario=2025, metadados={},
        paginas=[documentos.Pagina(1, "texto sintetico", None)],
    )  # fmt: skip
    await documentos.registrar(engine, novo)
    await documentos.liberar_para_extracao(engine, novo.id)
    return novo.id


async def _reservado(engine: AsyncEngine) -> documentos.Reserva:
    documento_id = await _pendente(engine)
    [reserva] = await documentos.reservar_pendentes(engine, dossie=DOSSIE)
    assert reserva.id == documento_id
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
    trocado = uuid.uuid4().hex  # o id não é o da reserva: não marca nenhum dos dois
    assert not await documentos.marcar_extracao(engine, trocado, "concluida", reserva=nova)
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


# ----------------------------------------------- pool pequeno (rodada 2 do Coruja no #217)


class _Grafo:
    """Um grafo sem o dossiê: o documento vai para revisão, com um plano a executar. Com
    `ocupar`, a primeira leitura deixa outra requisição com a conexão que sobrava no pool."""

    def __init__(self, ocupar: AsyncEngine | None = None) -> None:
        self._ocupar = ocupar
        self.ocupada: AsyncConnection | None = None

    async def read(self, *_: Any, **__: Any) -> list[Any]:
        if self._ocupar is not None and self.ocupada is None:
            self.ocupada = await self._ocupar.connect()
        return []


@asynccontextmanager
async def _com_pool(
    banco: Settings, conexoes: int, espera_s: float = 5.0
) -> AsyncIterator[AsyncEngine]:
    engine = create_db_engine(banco.model_copy(update={
        "postgres_pool_size": conexoes, "postgres_max_overflow": 0,
        "postgres_connect_timeout_s": espera_s,
    }))  # fmt: skip
    try:
        yield engine
    finally:
        await engine.dispose()


async def _lote(
    engine: AsyncEngine, planos: list[Any], grafo: _Grafo | None = None
) -> dict[str, Any]:
    """Um documento da fila pelo pipeline, com o gancho de verdade e o executor falso."""
    grafo = grafo or _Grafo()
    return await extrator_processar.processar(
        engine, grafo, ambiente="test", executar_plano=planos.append, limite=1, dossie=DOSSIE,  # type: ignore[arg-type]
        classificar=gancho(engine, grafo),  # type: ignore[arg-type]
    )  # fmt: skip


@pytest.mark.parametrize("conexoes", [2, 4])
async def test_posses_deixam_conexao_para_o_trabalho(banco: Settings, conexoes: int) -> None:
    """Tantos lotes ao mesmo tempo quantas conexões: se todas ficassem com as posses, nenhum
    conseguiria ler o documento, e a falta de conexão viraria `erro` de todos."""
    planos: list[Any] = []
    async with _com_pool(banco, conexoes) as engine:
        for _ in range(conexoes):
            await _pendente(engine)
        await asyncio.gather(*(_lote(engine, planos) for _ in range(conexoes)))
        assert await _status(engine) == ["concluida"] * conexoes
    assert len(planos) == conexoes


async def test_com_uma_conexao_so_a_extracao_e_recusada_antes_de_reservar(
    banco: Settings,
) -> None:
    planos: list[Any] = []
    async with _com_pool(banco, 1) as engine:
        await _pendente(engine)
        with pytest.raises(documentos.PoolInsuficienteError):
            await _lote(engine, planos)
        assert await _status(engine) == ["pendente"]
    assert planos == []


@pytest.mark.parametrize("no_classificador", [False, True])
async def test_falta_de_conexao_devolve_o_documento_a_fila(
    banco: Settings, no_classificador: bool
) -> None:
    """Outra parte da api ficou com a conexão que sobrava, e o prazo do pool estourou dentro da
    posse. Não é defeito do documento: nem `erro`, nem `concluida` sem classificação."""
    planos: list[Any] = []
    async with _com_pool(banco, 2, espera_s=2.0) as engine:
        await _pendente(engine)
        grafo = _Grafo(ocupar=engine)
        if not no_classificador:
            await grafo.read()  # já ocupada antes de o pipeline ler o documento
        resumo = await _lote(engine, planos, grafo)
        assert grafo.ocupada is not None
        await grafo.ocupada.close()
        assert await _status(engine) == ["pendente"]
        assert (resumo["devolvidos"], resumo["erro"], planos) == (1, 0, [])
        await _lote(engine, planos)  # com a conexão livre de novo, o mesmo documento conclui
        assert await _status(engine) == ["concluida"]
