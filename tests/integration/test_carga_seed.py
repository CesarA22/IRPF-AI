"""Seed do Grafo 1 num Neo4j 5 real: dono explícito, relações externas e campos retirados."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase

from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, Seed, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

EXTERNOS = ["ext:fonte-legislacao", "ext:dispositivo"]


def _limpar(driver: Driver) -> None:
    driver.execute_query(
        "MATCH (n) WHERE n.carga = 'seed-nucleo' OR n.retirado_do_seed IS NOT NULL "
        "OR n.id IN $ext DETACH DELETE n",
        {"ext": EXTERNOS},
    )
    driver.execute_query("MATCH (c:CargaControle {id: 'normativo-seed'}) DELETE c")


@pytest.fixture
def driver(neo4j_conn: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(neo4j_conn.uri, auth=(neo4j_conn.username, neo4j_conn.password)) as d:
        _limpar(d)
        yield d
        _limpar(d)


def _carregar(conn: Neo4jConn, seed: Seed) -> Any:
    plano = plano_seed(seed, "development")
    return executar(
        copy.deepcopy(plano),
        uri=conn.uri,
        usuario=conn.username,
        senha=conn.password,
        banco="neo4j",
    )


def _um(driver: Driver, cypher: str, params: dict[str, Any] | None = None) -> Any:
    registros, _, _ = driver.execute_query(cypher, params or {})
    return registros[0]


def test_varredura_nao_toca_fonte_manual_de_outra_carga(
    driver: Driver, neo4j_conn: Neo4jConn
) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(neo4j_conn, seed)
    driver.execute_query(
        "CREATE (f:Fonte:Normativo {id: 'ext:fonte-legislacao', origem: 'manual', status: 'aprovado', versao_carga: 'outra'}) "
        "CREATE (d:Dispositivo:Normativo {id: 'ext:dispositivo', origem: 'manual', versao_carga: 'outra'}) "
        "CREATE (d)-[:PERTENCE_A {origem: 'manual', versao_carga: 'outra'}]->(f)"
    )
    _carregar(neo4j_conn, seed)
    _carregar(neo4j_conn, seed)
    r = _um(
        driver,
        "MATCH (:Dispositivo {id: 'ext:dispositivo'})-[p:PERTENCE_A]->(f:Fonte {id: 'ext:fonte-legislacao'}) RETURN count(p) AS n",
    )
    assert r["n"] == 1


def test_no_retirado_do_seed_com_vinculo_externo_fica(
    driver: Driver, neo4j_conn: Neo4jConn
) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(neo4j_conn, seed)
    driver.execute_query(
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) "
        "CREATE (:Dispositivo:Normativo {id: 'ext:dispositivo', versao_carga: 'outra'})-[:PERTENCE_A {versao_carga: 'outra'}]->(f)"
    )
    sem_fonte = seed.model_copy(
        update={"fontes": [f for f in seed.fontes if f.id != "cp:manual-interno"]}
    )
    _carregar(neo4j_conn, sem_fonte)
    r = _um(
        driver,
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) "
        "RETURN f.carga AS carga, f.retirado_do_seed AS retirado, COUNT { (:Dispositivo)-[:PERTENCE_A]->(f) } AS vinculos",
    )
    assert r["carga"] is None
    assert r["retirado"] is not None
    assert r["vinculos"] == 1
    # nó retirado sem vínculo externo sai de vez
    sem_secao = sem_fonte.model_copy(
        update={"fontes": [f for f in sem_fonte.fontes if f.id != "rfb:manual-receita-federal"]}
    )
    _carregar(neo4j_conn, sem_secao)
    assert (
        _um(driver, "MATCH (f:Fonte {id: 'rfb:manual-receita-federal'}) RETURN count(f) AS n")["n"]
        == 0
    )


def test_condicao_retirada_do_yaml_sai_do_grafo(driver: Driver, neo4j_conn: Neo4jConn) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(neo4j_conn, seed)
    consulta = "MATCH (:TipoItem {codigo: 'TI-PARTICIPACAO-SOCIETARIA'})-[e:EXIGE]->(:TipoDocumento {codigo: 'TD-ATO-SOCIETARIO'}) RETURN e.condicao AS c"
    assert _um(driver, consulta)["c"] is not None
    exige = [
        e.model_copy(
            update={"documentos": [d.model_copy(update={"condicao": None}) for d in e.documentos]}
        )
        for e in seed.exige
    ]
    incondicional = seed.model_copy(update={"exige": exige})
    _carregar(neo4j_conn, incondicional)
    segunda = _carregar(neo4j_conn, incondicional)
    assert _um(driver, consulta)["c"] is None
    assert segunda["contadores"]["relationships_created"] == 0
    assert segunda["contadores"]["relationships_deleted"] == 0
