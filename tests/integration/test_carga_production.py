"""Entrada oficial de carga em production (#301) num Neo4j 5 real: a carga entra inteira ou nada
muda, e nada do que já existia é apagado.

A carga dos sintéticos apaga por desenho o sintético que não está no plano: o módulo roda no Neo4j
exclusivo (``neo4j_exclusivo``), nunca no de ``TEST_NEO4J_URI`` (#289).
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines.carga_production import RecusaError, aplicar
from irpf_ai.pipelines.carga_remota import ColisaoError
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-production-" + "x" * 32)


@pytest.fixture(scope="module")
def plano() -> dict[str, Any]:
    gerado = gerar(carregar_spec(SPEC_PADRAO), lambda cpf: pseudonimizar_cpf(cpf, CHAVE))
    return plano_sintetico(gerado, "production")


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        yield d


def _aplicar(conn: Neo4jConn, plano: dict[str, Any]) -> dict[str, Any]:
    # A execução troca as datas do plano no lugar: cada uma recebe a sua cópia.
    acesso = {"uri": conn.uri, "usuario": conn.username, "senha": conn.password, "banco": "neo4j"}
    return aplicar(copy.deepcopy(plano), **acesso)


def _foto(driver: Driver) -> list[str]:
    """Cada nó e cada relação por inteiro, menos a hora em que a carga foi concluída."""
    registros, _, _ = driver.execute_query(
        "MATCH (n) RETURN labels(n) AS tipo, properties(n) AS props, null AS de, null AS para "
        "UNION ALL MATCH (a)-[r]->(b) RETURN [type(r)] AS tipo, properties(r) AS props, "
        "elementId(a) AS de, elementId(b) AS para"
    )
    foto = [r.data() for r in registros]
    for r in foto:
        r["props"].pop("concluida_em", None)
        r["props"] = sorted(r["props"].items())
    return sorted(map(str, foto))


def test_a_carga_entra_e_repetir_nao_muda_nada(
    driver: Driver, neo4j_exclusivo: Neo4jConn, plano: dict[str, Any], caplog: Any
) -> None:
    primeira = _aplicar(neo4j_exclusivo, plano)["contadores"]
    foto = _foto(driver)
    segunda = _aplicar(neo4j_exclusivo, plano)["contadores"]
    assert primeira["nodes_created"] > 200
    assert primeira["relationships_created"] > 300
    assert [v for k, v in segunda.items() if k != "properties_set"] == [0] * (len(segunda) - 1)
    assert _foto(driver) == foto
    # O aviso do servidor traz o nome do banco: nenhum chega ao log.
    assert not [r for r in caplog.records if r.name.startswith("neo4j")]


def _comando(cypher: str, *, guarda: bool = False) -> dict[str, Any]:
    return {"cypher": cypher, "params": {}, "guarda": guarda}


@pytest.mark.parametrize(
    "ja_existia",
    [
        pytest.param("CREATE (:Documento:Contribuinte {hash: 'do-app', sintetico: true})", id="nó"),
        pytest.param(
            "MATCH (p:PessoaFisica), (d:Dossie {id: 'SINT-CT-001'}) WITH p, d LIMIT 1 "
            "CREATE (p)-[:PARENTE_DE {versao_carga: 'outra'}]->(d)",
            id="relação",
        ),
        pytest.param(
            "MATCH (d:Documento) WITH d LIMIT 1 SET d.decisao_do_consultor = 'aprovado'",
            id="propriedade de nó",
        ),
        pytest.param(
            "MATCH (:Documento)-[r:INTEGRA]->() WITH r LIMIT 1 SET r.nota = 'x'",
            id="propriedade de relação",
        ),
    ],
)
def test_a_propria_carga_apagaria_o_que_ja_existia_e_nada_dela_entra(
    driver: Driver, neo4j_exclusivo: Neo4jConn, plano: dict[str, Any], ja_existia: str
) -> None:
    """O plano de verdade: a varredura dos sintéticos e o ``SET n = ...`` tiram o que não é dele."""
    _aplicar(neo4j_exclusivo, plano)
    driver.execute_query(ja_existia)
    antes = _foto(driver)
    novo = _comando("CREATE (:Fonte:Normativo {id: 'nova'})")
    with pytest.raises(RecusaError):
        _aplicar(neo4j_exclusivo, {**plano, "comandos": [novo, *plano["comandos"]]})
    assert _foto(driver) == antes


@pytest.mark.parametrize("guarda", [False, True], ids=["comando", "guarda"])
@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH ()-[r:INTEGRA]->() WITH r LIMIT 1 DELETE r",
        "MATCH (d:Documento) WITH d LIMIT 1 DETACH DELETE d",
        "MATCH (f:Fonte {id: 'nova'}) DELETE f",
        "MATCH (:Fonte {id: 'a'})-[r]->() DELETE r",
        "MATCH (d:Dossie {id: 'SINT-CT-001'}) REMOVE d:Contribuinte",
        "MATCH (d:Dossie {id: 'SINT-CT-001'}) REMOVE d.status",
        "MATCH ()-[r:INTEGRA]->() WITH r LIMIT 1 SET r.versao_carga = null",
    ],
    ids=[
        "relação",
        "nó",
        "nó da carga",
        "relação da carga",
        "rótulo",
        "propriedade",
        "propriedade de relação",
    ],
)
def test_exclusao_em_qualquer_comando_desfaz_tudo(
    driver: Driver, neo4j_exclusivo: Neo4jConn, plano: dict[str, Any], cypher: str, guarda: bool
) -> None:
    """Uma guarda que apaga e devolve 0 colisões não passa: vale o contador do Neo4j, não o papel
    do comando no plano."""
    _aplicar(neo4j_exclusivo, plano)
    antes = _foto(driver)
    comandos = [
        _comando("CREATE (:Fonte:Normativo {id: 'nova'})"),
        _comando("CREATE (:Fonte:Normativo {id: 'a'})-[:TESTE]->(:Fonte:Normativo {id: 'b'})"),
        _comando(f"{cypher} RETURN 0 AS colisoes", guarda=guarda),
        _comando("CREATE (:Fonte:Normativo {id: 'depois'})"),
    ]
    with pytest.raises(RecusaError):
        _aplicar(neo4j_exclusivo, {**plano, "comandos": comandos})
    assert _foto(driver) == antes


def test_a_colisao_que_a_guarda_encontra_recusa_a_carga(
    driver: Driver, neo4j_exclusivo: Neo4jConn, plano: dict[str, Any]
) -> None:
    comandos = [
        _comando("CREATE (:Fonte:Normativo {id: 'nova'})"),
        _comando("MATCH (f:Fonte {id: 'nova'}) RETURN count(f) AS colisoes", guarda=True),
    ]
    with pytest.raises(ColisaoError):
        _aplicar(neo4j_exclusivo, {**plano, "comandos": comandos})
    assert _foto(driver) == []


@pytest.mark.parametrize("guarda", [False, True], ids=["comando", "guarda"])
@pytest.mark.parametrize(
    ("tipo", "nome"), [("CONSTRAINT", "teste_301_r"), ("INDEX", "teste_301_i")]
)
def test_nem_indice_nem_restricao_saem(
    driver: Driver,
    neo4j_exclusivo: Neo4jConn,
    plano: dict[str, Any],
    tipo: str,
    nome: str,
    guarda: bool,
) -> None:
    driver.execute_query(
        "CREATE CONSTRAINT teste_301_r IF NOT EXISTS FOR (n:Teste301) REQUIRE n.id IS UNIQUE"
    )
    driver.execute_query("CREATE INDEX teste_301_i IF NOT EXISTS FOR (n:Teste301) ON (n.nome)")
    with pytest.raises(RecusaError):
        _aplicar(
            neo4j_exclusivo, {**plano, "comandos": [_comando(f"DROP {tipo} {nome}", guarda=guarda)]}
        )
    # A restrição tem um índice com o mesmo nome.
    registros, _, _ = driver.execute_query(
        "SHOW INDEXES YIELD name WHERE name = $nome RETURN name", {"nome": nome}
    )
    assert len(registros) == 1
