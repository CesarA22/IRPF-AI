"""Seed do Grafo 1 num Neo4j 5 real: dono explícito, relações externas e campos retirados.

O seed é global (as chaves ``codigo``/``numero`` são únicas no banco todo): carregá-lo num
Neo4j compartilhado tomaria os nós de quem já estiver lá. Por isso estes testes sobem um
Neo4j EXCLUSIVO e descartável (testcontainers), mesmo com ``TEST_NEO4J_URI`` definido, e só
zeram esse banco. Uma sentinela no banco compartilhado confirma que ele não é tocado.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase

from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, Seed, carregar_seed, plano_seed
from tests.integration.conftest import NEO4J_IMAGE, Neo4jConn

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def exclusivo(neo4j_conn: Neo4jConn) -> Iterator[Neo4jConn]:
    """Neo4j só destes testes. A sentinela no banco compartilhado precisa sobreviver."""
    from testcontainers.community.neo4j import Neo4jContainer

    marca = f"sentinela-seed-{uuid.uuid4()}"
    auth = (neo4j_conn.username, neo4j_conn.password)
    with GraphDatabase.driver(neo4j_conn.uri, auth=auth) as compartilhado:
        compartilhado.execute_query(
            "CREATE (f:Fonte:Normativo {id: $id, origem: 'manual', retirado_do_seed: 'x'}) "
            "CREATE (:Dispositivo:Normativo {id: $id + '-d'})-[:PERTENCE_A]->(f)",
            {"id": marca},
        )
        with Neo4jContainer(NEO4J_IMAGE) as container:
            conn = Neo4jConn(
                uri=container.get_connection_url(),
                username=container.username,
                password=container.password,
            )
            assert conn.uri != neo4j_conn.uri
            yield conn
        registros, _, _ = compartilhado.execute_query(
            "MATCH (:Dispositivo {id: $id + '-d'})-[p:PERTENCE_A]->(:Fonte {id: $id}) "
            "RETURN count(p) AS n",
            {"id": marca},
        )
        assert registros[0]["n"] == 1, "a sentinela do banco compartilhado foi tocada"
        compartilhado.execute_query(
            "MATCH (n) WHERE n.id IN [$id, $id + '-d'] DETACH DELETE n", {"id": marca}
        )


@pytest.fixture
def driver(exclusivo: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(exclusivo.uri, auth=(exclusivo.username, exclusivo.password)) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")  # banco exclusivo deste módulo
        yield d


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
    driver: Driver, exclusivo: Neo4jConn
) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    driver.execute_query(
        "CREATE (f:Fonte:Normativo {id: 'ext:fonte-legislacao', origem: 'manual', status: 'aprovado', versao_carga: 'outra'}) "
        "CREATE (d:Dispositivo:Normativo {id: 'ext:dispositivo', origem: 'manual', versao_carga: 'outra'}) "
        "CREATE (d)-[:PERTENCE_A {origem: 'manual', versao_carga: 'outra'}]->(f)"
    )
    _carregar(exclusivo, seed)
    _carregar(exclusivo, seed)
    r = _um(
        driver,
        "MATCH (:Dispositivo {id: 'ext:dispositivo'})-[p:PERTENCE_A]->(f:Fonte {id: 'ext:fonte-legislacao'}) RETURN count(p) AS n",
    )
    assert r["n"] == 1


def test_no_retirado_do_seed_com_vinculo_externo_fica(driver: Driver, exclusivo: Neo4jConn) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    driver.execute_query(
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) "
        "CREATE (:Dispositivo:Normativo {id: 'ext:dispositivo', versao_carga: 'outra'})-[:PERTENCE_A {versao_carga: 'outra'}]->(f)"
    )
    sem_fonte = seed.model_copy(
        update={"fontes": [f for f in seed.fontes if f.id != "cp:manual-interno"]}
    )
    _carregar(exclusivo, sem_fonte)
    r = _um(
        driver,
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) "
        "RETURN f.carga AS carga, f.retirado_do_seed AS retirado, COUNT { (:Dispositivo)-[:PERTENCE_A]->(f) } AS vinculos",
    )
    assert r["carga"] is None
    assert r["retirado"] is not None
    assert r["vinculos"] == 1
    # de volta ao seed: a marca volta e o estado "retirado" some
    _carregar(exclusivo, seed)
    r = _um(
        driver,
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) RETURN f.carga AS carga, "
        "f.retirado_do_seed AS retirado",
    )
    assert (r["carga"], r["retirado"]) == ("seed-nucleo", None)
    _carregar(exclusivo, sem_fonte)
    # nó retirado sem vínculo externo sai de vez
    sem_secao = sem_fonte.model_copy(
        update={"fontes": [f for f in sem_fonte.fontes if f.id != "rfb:manual-receita-federal"]}
    )
    _carregar(exclusivo, sem_secao)
    assert (
        _um(driver, "MATCH (f:Fonte {id: 'rfb:manual-receita-federal'}) RETURN count(f) AS n")["n"]
        == 0
    )


def test_condicao_retirada_do_yaml_sai_do_grafo(driver: Driver, exclusivo: Neo4jConn) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    consulta = "MATCH (:TipoItem {codigo: 'TI-PARTICIPACAO-SOCIETARIA'})-[e:EXIGE]->(:TipoDocumento {codigo: 'TD-ATO-SOCIETARIO'}) RETURN e.condicao AS c"
    assert _um(driver, consulta)["c"] is not None
    exige = [
        e.model_copy(
            update={"documentos": [d.model_copy(update={"condicao": None}) for d in e.documentos]}
        )
        for e in seed.exige
    ]
    incondicional = seed.model_copy(update={"exige": exige})
    _carregar(exclusivo, incondicional)
    segunda = _carregar(exclusivo, incondicional)
    assert _um(driver, consulta)["c"] is None
    assert segunda["contadores"]["relationships_created"] == 0
    assert segunda["contadores"]["relationships_deleted"] == 0
