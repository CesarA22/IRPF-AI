"""Dossiê sem documentos carregados (#347, ADR 0017) com o motor e as regras reais num Neo4j 5.

O SINT-CT-001 tem supressões conhecidas da V02 e da V04 (gabarito). Com a marca
``documentos_carregados = false``, o motor não aponta item a item: devolve o resultado único do
dossiê, e a gravação não encerra os apontamentos antigos dessas verificações.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.checks.verificador.apontamentos import gravar
from irpf_ai.checks.verificador.motor import rodar
from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

DOSSIE = "SINT-CT-001"
CHAVE = SecretStr("chave-de-teste-sem-documentos-" + "s" * 32)


def _carregar(conn: Neo4jConn, plano: dict[str, Any]) -> None:
    executar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username, senha=conn.password,
             banco="neo4j")  # fmt: skip


@pytest.fixture
def grafo(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
        gerado = gerar(carregar_spec(SPEC_PADRAO), lambda cpf: pseudonimizar_cpf(cpf, CHAVE))
        _carregar(neo4j_exclusivo, plano_sintetico(gerado, "development"))
        yield d
        d.execute_query("MATCH (n) DETACH DELETE n")


@pytest.fixture
async def cliente(neo4j_exclusivo: Neo4jConn, grafo: Driver) -> AsyncIterator[GraphClient]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    g = GraphClient(AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth), database="neo4j",
                    query_timeout_s=10)  # fmt: skip
    yield g
    await g.close()


def _vigentes(grafo: Driver) -> dict[str, int]:
    registros, _, _ = grafo.execute_query(
        "MATCH (:Dossie {id: $d})-[:TEM_APONTAMENTO]->(a:Apontamento {vigente: true}) "
        "RETURN a.verificacao_codigo AS v, count(a) AS n",
        d=DOSSIE,
    )
    return {r["v"]: r["n"] for r in registros}


async def test_sem_documentos_o_motor_nao_aponta_item_a_item_e_nao_encerra_o_antigo(
    grafo: Driver, cliente: GraphClient
) -> None:
    com = await rodar(cliente, DOSSIE)
    pendentes = {r.achado.verificacao for r in com.apontamentos if r.achado.situacao == "pendente"}
    assert {"V02", "V04"} <= pendentes  # o gabarito do SINT-CT-001
    assert com.documentos_nao_carregados is None
    await gravar(cliente, com)
    antes = _vigentes(grafo)

    grafo.execute_query("MATCH (d:Dossie {id: $d}) SET d.documentos_carregados = false", d=DOSSIE)
    sem = await rodar(cliente, DOSSIE)
    assert not [r for r in sem.apontamentos + sem.sinalizados if r.achado.situacao == "pendente"]
    aviso = sem.documentos_nao_carregados
    assert aviso is not None
    assert aviso.ref == f"Dossie:{DOSSIE}"
    assert "ainda não foram carregados" in aviso.mensagem
    suprimidos = dict(aviso.suprimidos)
    assert {"V02", "V04"} <= set(suprimidos)
    assert not set(suprimidos) & set(sem.avaliadas)
    # O que só compara itens da própria declaração segue avaliado.
    assert {r.achado.verificacao for r in sem.apontamentos} <= set(sem.avaliadas)

    await gravar(cliente, sem)
    depois = _vigentes(grafo)
    for codigo in suprimidos:
        assert depois.get(codigo) == antes.get(codigo), (
            codigo
        )  # nada encerrado como não reproduzido
