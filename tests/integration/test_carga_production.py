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


@pytest.mark.parametrize(
    ("ja_existia", "comando"),
    [
        pytest.param(
            "CREATE (:Documento:Contribuinte {hash: 'do-app', sintetico: true})", None, id="nó"
        ),
        pytest.param(
            "MATCH (p:PessoaFisica), (d:Dossie {id: 'SINT-CT-001'}) WITH p, d LIMIT 1 "
            "CREATE (p)-[:PARENTE_DE {versao_carga: 'outra'}]->(d)",
            None,
            id="relação",
        ),
        pytest.param(
            "MATCH (d:Documento) WITH d LIMIT 1 SET d.decisao_do_consultor = 'aprovado'",
            None,
            id="propriedade de nó",
        ),
        pytest.param(
            "MATCH (:Documento)-[r:INTEGRA]->() WITH r LIMIT 1 SET r.nota = 'x'",
            None,
            id="propriedade de relação",
        ),
        pytest.param(
            "MATCH (d:Dossie {id: 'SINT-CT-001'}) SET d:Prioritario",
            "MATCH (d:Prioritario) REMOVE d:Prioritario",
            id="rótulo",
        ),
    ],
)
def test_se_algo_fosse_apagado_nada_da_carga_entra(
    driver: Driver,
    neo4j_exclusivo: Neo4jConn,
    plano: dict[str, Any],
    ja_existia: str,
    comando: str | None,
) -> None:
    _aplicar(neo4j_exclusivo, plano)
    driver.execute_query(ja_existia)
    antes = _foto(driver)
    outra = copy.deepcopy(plano)
    novos = ["CREATE (:Fonte:Normativo {id: 'nova'})", *([comando] if comando else [])]
    outra["comandos"] = [*({"cypher": c, "params": {}} for c in novos), *outra["comandos"]]
    with pytest.raises(RecusaError, match="a carga apagaria"):
        _aplicar(neo4j_exclusivo, outra)
    assert _foto(driver) == antes
