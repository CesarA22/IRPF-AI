"""Execução encadeada do Orquestrador (#169, parte 2) pela ROTA, com Postgres e Neo4j reais.

Documentos SINTÉTICOS registrados como a ingestão registra (os helpers do teste do Extrator) e o
seed versionado no Grafo 1, para o Classificador e o Verificador rodarem de verdade. Os bancos, o
executor e o gancho vêm da própria api: nada da cadeia é falso.
"""

from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr
from sqlalchemy import text

from irpf_ai.agents.orquestrador import execucao
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.db import documentos, migrate
from irpf_ai.db.engine import create_db_engine
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from tests.conftest import liberar_sessao
from tests.integration.conftest import Neo4jConn
from tests.integration.test_extrator_processar import DOCS, _membro, _primeiro, _registrar

pytestmark = pytest.mark.integration

INFORMES = [d for d in DOCS if d.tipo == "TD-INFORME-RENDIMENTOS-PJ"][:2]


@pytest.fixture(scope="module")
def grafo1(neo4j_exclusivo: Neo4jConn) -> Neo4jConn:
    """O seed uma vez por módulo: a limpeza de cada teste só tira o Grafo 2."""
    executar(
        copy.deepcopy(plano_seed(carregar_seed(DIR_PADRAO), "development")),
        uri=neo4j_exclusivo.uri,
        usuario=neo4j_exclusivo.username,
        senha=neo4j_exclusivo.password,
        banco="neo4j",
    )
    return neo4j_exclusivo


@pytest.fixture
def driver(grafo1: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(grafo1.uri, auth=(grafo1.username, grafo1.password)) as d:
        yield d
        d.execute_query("MATCH (n:Contribuinte) DETACH DELETE n")


@pytest.fixture
def settings(postgres_isolado: Settings, grafo1: Neo4jConn) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={
        "neo4j_uri": grafo1.uri, "neo4j_username": grafo1.username,
        "neo4j_password": SecretStr(grafo1.password),
    })  # fmt: skip


@pytest.fixture
def api(settings: Settings) -> Iterator[TestClient]:
    app = liberar_sessao(create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit()))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def dossie() -> str:
    return f"SINT-CT-T{uuid.uuid4().hex[:8]}"


def _chamar(api: TestClient, dossie: str, limite: int = 1) -> dict[str, Any]:
    r = api.post(f"/v1/dossies/{dossie}/orquestracao", json={"limite": limite})
    assert r.status_code == 200, r.text
    return dict(r.json())


def _estados(corpo: dict[str, Any]) -> dict[str, str]:
    return {e["nome"]: e["estado"] for e in corpo["etapas"]}


def _contagem(corpo: dict[str, Any], etapa: str) -> dict[str, int]:
    return next(dict(e["contagem"]) for e in corpo["etapas"] if e["nome"] == etapa)


def _fila(settings: Settings, dossie: str) -> dict[str, int]:
    async def contar() -> dict[str, int]:
        engine = create_db_engine(settings)
        try:
            return await documentos.contar_extracao(engine, dossie)
        finally:
            await engine.dispose()

    return asyncio.run(contar())


def _com_informes(settings: Settings, driver: Driver, dossie: str) -> None:
    for doc in INFORMES:
        _membro(driver, settings, dossie, doc.cpfs["beneficiario"], str(doc.gabarito["fonte_cnpj"]))
        _registrar(settings, driver, doc, dossie)


def _apontamentos(driver: Driver, dossie: str) -> list[dict[str, Any]]:
    registros, _, _ = driver.execute_query(
        "MATCH (:Dossie {id: $d})-[:TEM_APONTAMENTO]->(a:Apontamento) RETURN a.id AS id, "
        "a.verificacao_codigo AS codigo, a.vigente AS vigente, toString(a.criado_em) AS criado_em "
        "ORDER BY a.id",
        {"d": dossie},
    )
    return [r.data() for r in registros]


def test_cadeia_em_passos_com_limite_por_chamada(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)
    outro = f"SINT-CT-T{uuid.uuid4().hex[:8]}"
    _membro(driver, settings, outro, INFORMES[0].cpfs["beneficiario"], None)
    _registrar(settings, driver, INFORMES[0], outro)

    primeira = _chamar(api, dossie)
    assert _estados(primeira) == {"ingestao": "concluida", "extrator": "pendente",
                                  "classificador": "pendente", "verificador": "aguardando"}  # fmt: skip
    assert _contagem(primeira, "extrator")["processados_nesta_chamada"] == 1
    assert (primeira["chamar_de_novo"], primeira["completa"], primeira["verificador"]) == (
        True,
        False,
        None,
    )

    segunda = _chamar(api, dossie)
    assert set(_estados(segunda).values()) == {"concluida"}
    assert (segunda["chamar_de_novo"], segunda["completa"]) == (False, True)
    assert _contagem(segunda, "classificador") == {"proposto": 2}  # o Classificador rodou

    assert _fila(settings, dossie) == {"concluida": 2}
    assert _fila(settings, outro) == {"pendente": 1}  # a fila de outro dossiê não foi tocada


def test_chamar_de_novo_nao_reprocessa_nem_duplica_apontamento(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    """O DARF é de 2025 e o dossiê, de 2026: o Extrator marca a divergência e a V11 aponta."""
    darf = _primeiro("TD-DARF")
    _membro(driver, settings, dossie, darf.cpfs["contribuinte"], None, ano=2026)
    _registrar(settings, driver, darf, dossie)

    primeira = _chamar(api, dossie, limite=10)
    assert _contagem(primeira, "extrator")["nesta_chamada_divergencia_periodo"] == 1
    gravados = _apontamentos(driver, dossie)
    assert "V11" in {a["codigo"] for a in gravados if a["vigente"]}

    segunda = _chamar(api, dossie, limite=10)
    assert _contagem(segunda, "extrator")["processados_nesta_chamada"] == 0
    assert (segunda["completa"], segunda["verificador"]["encerrados"]) == (True, 0)
    assert _apontamentos(driver, dossie) == gravados  # os mesmos nós, ainda vigentes


def test_duas_chamadas_ao_mesmo_tempo_nao_repetem_documento(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)
    with ThreadPoolExecutor(max_workers=2) as pool:
        respostas = list(pool.map(lambda _: _chamar(api, dossie), range(2)))
    assert [_contagem(r, "extrator")["processados_nesta_chamada"] for r in respostas] == [1, 1]
    assert _fila(settings, dossie) == {"concluida": 2}
    assert _chamar(api, dossie)["completa"]


def test_documento_abandonado_volta_a_fila_so_depois_do_prazo(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)

    async def reservar_e_morrer(ha_s: int) -> None:
        engine = create_db_engine(settings)
        try:
            await documentos.reservar_pendentes(engine, 2, dossie=dossie)
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE documentos SET extracao_atualizada_em = "
                         "now() - make_interval(secs => :s) WHERE dossie_id = :d"),
                    {"s": ha_s, "d": dossie},
                )  # fmt: skip
        finally:
            await engine.dispose()

    asyncio.run(reservar_e_morrer(60))  # recente: outra chamada ainda pode estar com eles
    recente = _chamar(api, dossie, limite=10)
    assert _estados(recente)["extrator"] == "em_andamento"
    assert _contagem(recente, "extrator")["retomados_nesta_chamada"] == 0
    assert (recente["chamar_de_novo"], recente["verificador"]) == (True, None)

    asyncio.run(reservar_e_morrer(execucao.ABANDONO_S + 60))
    retomada = _chamar(api, dossie, limite=10)
    assert _contagem(retomada, "extrator")["retomados_nesta_chamada"] == 2
    assert (retomada["completa"], retomada["chamar_de_novo"]) == (True, False)


def test_dossie_fora_do_grafo_e_404_e_a_fila_fica_como_estava(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)
    driver.execute_query("MATCH (d:Dossie {id: $d}) DETACH DELETE d", {"d": dossie})
    r = api.post(f"/v1/dossies/{dossie}/orquestracao", json={})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "dossie_nao_encontrado")
    assert _fila(settings, dossie) == {"pendente": 2}
