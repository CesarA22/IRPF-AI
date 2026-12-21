"""Carga dos dossiês sintéticos num Neo4j 5 real: idempotência, varredura e o contrato do C5."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-" + "x" * 32)


def _pseudo(cpf: str) -> str:
    return pseudonimizar_cpf(cpf, CHAVE)


@pytest.fixture
def driver(neo4j_conn: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(neo4j_conn.uri, auth=(neo4j_conn.username, neo4j_conn.password)) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        yield d
        d.execute_query("MATCH (n) DETACH DELETE n")


def _carregar(neo4j_conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(
        copy.deepcopy(plano),
        uri=neo4j_conn.uri,
        usuario=neo4j_conn.username,
        senha=neo4j_conn.password,
        banco="neo4j",
    )


def test_rodar_duas_vezes_nao_duplica_e_varre_o_que_saiu(
    driver: Driver, neo4j_conn: Neo4jConn
) -> None:
    spec = carregar_spec(SPEC_PADRAO)
    gerado = gerar(spec, _pseudo)
    plano = plano_sintetico(gerado, "development")

    primeira = _carregar(neo4j_conn, plano)
    segunda = _carregar(neo4j_conn, plano)
    assert primeira["contadores"]["nodes_created"] == len(gerado.nos) + 1  # + CargaControle
    assert primeira["contadores"]["relationships_created"] == len(gerado.rels)
    for contador in (
        "nodes_created",
        "relationships_created",
        "nodes_deleted",
        "relationships_deleted",
    ):
        assert segunda["contadores"][contador] == 0, contador
    assert primeira["por_label"] == segunda["por_label"]
    assert primeira["por_label"]["Contribuinte"] == len(gerado.nos)

    # Datas como DATE e o C5 do Sinapse: ativos do dossiê em 31/12, custo, declaração, BRL
    registros, _, _ = driver.execute_query(
        "MATCH (d:Dossie {id: 'CT-001'})<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)"
        "-[:POSSUI]->(i:ItemPatrimonial {natureza: 'ativo'})-[:TEM_SALDO]->(s:Saldo) "
        "WHERE s.data = date({year: d.ano_calendario, month: 12, day: 31}) "
        "AND s.base = 'custo' AND s.fonte_dado = 'declaracao' AND s.moeda = 'BRL' "
        "RETURN sum(s.valor) AS total"
    )
    assert registros[0]["total"] == pytest.approx(150000.00 + 78150.40 + 850000.00)

    # Mudou a especificação (saiu o CT-008): a nova versão varre o que não foi regravado
    menor = spec.model_copy(update={"dossies": spec.dossies[:-1]})
    _carregar(neo4j_conn, plano_sintetico(gerar(menor, _pseudo), "development"))
    registros, _, _ = driver.execute_query(
        "MATCH (d:Dossie) RETURN count(d) AS dossies, "
        "COUNT { MATCH (i:ItemPatrimonial) WHERE i.id STARTS WITH 'CT-008/' } AS itens_ct008"
    )
    assert (registros[0]["dossies"], registros[0]["itens_ct008"]) == (len(spec.dossies) - 1, 0)
