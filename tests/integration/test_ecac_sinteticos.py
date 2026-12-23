"""Carga sintética das consultas do e-CAC sobre os SINT-CT, num Neo4j 5 real (#132, ADR 0010).

É o que a medição do Verificador usa offline: #11 + consultas, pelo mesmo parser e plano do
Extrator, sem worker nem OCR.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest
import yaml
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.pipelines import ecac_sinteticos as ecac
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-ecac-integracao-" + "s" * 32)
SPEC, CASOS = carregar_spec(SPEC_PADRAO), ecac.carregar_ecac()


@pytest.fixture
def conn(neo4j_exclusivo: Neo4jConn) -> Neo4jConn:
    return neo4j_exclusivo


@pytest.fixture
def driver(conn: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(conn.uri, auth=(conn.username, conn.password)) as d:
        yield d
        d.execute_query("MATCH (n:Contribuinte) DETACH DELETE n")
        d.execute_query("MATCH (c:CargaControle) DELETE c")


def _executar(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username,
                    senha=conn.password, banco="neo4j")  # fmt: skip


def _carregar(conn: Neo4jConn) -> None:
    _executar(conn, plano_sintetico(gerar(SPEC, lambda c: pseudonimizar_cpf(c, CHAVE)), "test"))
    planos, _ = ecac.planos_ecac(
        SPEC, CASOS, "test",
        pseudonimizar_texto=lambda t: pseudonimizar_texto(t, CHAVE),
        pseudonimizar_cpf=lambda c: pseudonimizar_cpf(c, CHAVE),
    )  # fmt: skip
    for p in planos:
        _executar(conn, p)


def _retrato(driver: Driver) -> tuple[Any, ...]:
    registros, _, _ = driver.execute_query(
        "MATCH (n:Contribuinte) WITH count(n) AS nos "
        "MATCH ()-[r]->() WITH nos, count(r) AS rels "
        "MATCH (f:FatoFiscal {fonte_dado: 'ecac'}) RETURN nos, rels, count(f) AS ecac"
    )
    return tuple(registros[0].values())


def test_gabarito_do_ecac_existe_no_grafo_e_a_carga_e_idempotente(
    conn: Neo4jConn, driver: Driver
) -> None:
    _carregar(conn)
    g = yaml.safe_load(ecac.GABARITO_ECAC.read_text(encoding="utf-8"))
    for caso in g["casos"]:
        alvo, documento = caso["alvo"].split(":", 1)[1], caso["documento"].split(":", 1)[1]
        registros, _, _ = driver.execute_query(
            "MATCH (d:Dossie {id: $dossie})-[:CONTEM]->(f:FatoFiscal {id: $alvo, fonte_dado: 'ecac'})"
            "-[:EXTRAIDO_DE]->(doc:Documento {hash: $doc})-[:INTEGRA]->(d) RETURN count(f) AS n",
            {"dossie": caso["dossie"], "alvo": alvo, "doc": documento},
        )
        assert registros[0]["n"] == 1, caso
        if "recebido" in caso:  # o recebido é o fato do #11, sem fonte_dado
            registros, _, _ = driver.execute_query(
                "MATCH (f:FatoFiscal {id: $id}) WHERE f.fonte_dado IS NULL RETURN count(f) AS n",
                {"id": caso["recebido"].split(":", 1)[1]},
            )
            assert registros[0]["n"] == 1, caso
    registros, _, _ = driver.execute_query(
        "MATCH (doc:Documento {tipo_extraido: 'TD-INFORME-RENDIMENTOS-PJ', "
        "extracao_status: 'revisao'})-[:INTEGRA]->(:Dossie {id: 'SINT-CT-005'}) "
        "RETURN count(doc) AS n, COUNT { (:FatoFiscal)-[:EXTRAIDO_DE]->(doc) } AS fatos"
    )
    assert (registros[0]["n"], registros[0]["fatos"]) == (1, 0)  # o informe em revisão
    uma_vez = _retrato(driver)
    _carregar(conn)  # de novo: nada duplica
    assert _retrato(driver) == uma_vez
    _executar(conn, plano_sintetico(gerar(SPEC, lambda c: pseudonimizar_cpf(c, CHAVE)), "test"))
    assert _retrato(driver) == uma_vez  # a recarga do #11 não apaga o e-CAC
