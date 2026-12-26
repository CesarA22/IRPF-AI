"""Fila da ingestão → Extrator → Classificador → :Documento (#92 com o #91), com Postgres e
Neo4j reais e o seed versionado no Grafo 1."""

from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.agents.classificador.gravacao import gancho
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.documentos_sinteticos import lote
from irpf_ai.pipelines.extrator_processar import executor_local, processar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn
from tests.integration.test_extrator_processar import _membro, _registrar

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(postgres_isolado: Settings, neo4j_exclusivo: Neo4jConn) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={
        "neo4j_uri": neo4j_exclusivo.uri, "neo4j_username": neo4j_exclusivo.username,
        "neo4j_password": SecretStr(neo4j_exclusivo.password),
    })  # fmt: skip


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")  # banco exclusivo deste módulo
        executar(
            copy.deepcopy(plano_seed(carregar_seed(DIR_PADRAO), "development")),
            uri=neo4j_exclusivo.uri,
            usuario=neo4j_exclusivo.username,
            senha=neo4j_exclusivo.password,
            banco="neo4j",
        )
        yield d
        d.execute_query("MATCH (n) DETACH DELETE n")


def _processar(settings: Settings) -> dict[str, Any]:
    async def rodar() -> dict[str, Any]:
        engine = create_db_engine(settings)
        graph = GraphClient.from_settings(settings)
        try:
            return await processar(engine, graph, ambiente="test",
                                   executar_plano=executor_local(settings), limite=10,
                                   classificar=gancho(engine, graph))  # fmt: skip
        finally:
            await graph.close()
            await engine.dispose()

    return asyncio.run(rodar())


def test_documento_extraido_sai_com_a_proposta_do_classificador(
    settings: Settings, driver: Driver
) -> None:
    dossie = f"SINT-CT-T{uuid.uuid4().hex[:8]}"
    doc = next(d for d in lote(2, semente=11) if d.tipo == "TD-INFORME-RENDIMENTOS-PJ")
    assert doc.secoes is not None
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], str(doc.gabarito["fonte_cnpj"]))
    _registrar(settings, driver, doc, dossie)
    assert _processar(settings)["ok"] == 1
    registros, _, _ = driver.execute_query(
        "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie}
    )
    n = registros[0]["n"]
    assert (n["extracao_status"], n["tipo_extraido"]) == ("ok", "TD-INFORME-RENDIMENTOS-PJ")
    assert n["classificacao_status"] == "proposto"
    assert n["tipo_codigo"] == "TD-INFORME-RENDIMENTOS-PJ"
    assert tuple(n["secoes"]) == doc.secoes
    assert n["classificacao_camada"] == "extrator"
    assert n["classificacao_fontes"][0] == "TipoDocumento:TD-INFORME-RENDIMENTOS-PJ"
    # nada da ingestão se perdeu (SET += do Extrator e do Classificador)
    assert n["recebido_via"] == "ingestao"
