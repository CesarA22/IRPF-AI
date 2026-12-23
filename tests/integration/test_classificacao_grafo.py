"""Gravação da classificação no :Documento (#92, ADR 0008 seção 6) contra um Neo4j 5 real."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase

from irpf_ai.agents.classificador import aceite
from irpf_ai.agents.classificador.gravacao import propriedades
from irpf_ai.agents.classificador.modelos import Classificacao
from irpf_ai.graph import classificacao as grafo
from irpf_ai.graph.client import GraphClient
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration


@pytest.fixture
def ids() -> dict[str, str]:
    """Hashes e ids únicos: o Neo4j é compartilhado entre testes."""
    u = uuid.uuid4().hex
    return {"id": u, "hash": u * 2, "id_80": uuid.uuid4().hex, "hash_80": uuid.uuid4().hex * 2}


@pytest.fixture
def driver(neo4j_conn: Neo4jConn, ids: dict[str, str]) -> Iterator[Driver]:
    auth = (neo4j_conn.username, neo4j_conn.password)
    with GraphDatabase.driver(neo4j_conn.uri, auth=auth) as d:
        d.execute_query(
            "CREATE (:Documento:Contribuinte {id: $id, hash: $hash, recebido_via: 'ingestao', "
            "tipo_extraido: 'TD-DARF', extracao_status: 'ok'}), "
            "(:Documento:Contribuinte {id: $id_80, hash: $hash_80, recebido_via: 'declaracao', "
            "tipo_codigo: 'TD-DECLARACAO-ANTERIOR'})",
            ids,
        )
        yield d
        d.execute_query(
            "MATCH (n:Documento) WHERE n.hash IN [$hash, $hash_80] DETACH DELETE n", ids
        )


@pytest.fixture
async def graph(neo4j_conn: Neo4jConn) -> AsyncIterator[GraphClient]:
    auth = (neo4j_conn.username, neo4j_conn.password)
    g = GraphClient(
        AsyncGraphDatabase.driver(neo4j_conn.uri, auth=auth), database="neo4j", query_timeout_s=10
    )
    yield g
    await g.close()


def _proposta(tipo: str = "TD-DARF", secoes: tuple[int, ...] = (8, 12)) -> Classificacao:
    return Classificacao(
        documento_id="x",
        tipo_codigo=tipo,
        secoes=secoes,
        pasta="P-TESTE",
        camada="extrator",
        confianca=0.95,
        justificativa=("Tipo pelo layout que o Extrator reconheceu (extração ok).",),
        fontes=(f"TipoDocumento:{tipo}", *(f"SecaoDeclaracao:{n}" for n in secoes)),
    )


ABSTENCAO = Classificacao(
    documento_id="x",
    tipo_codigo=None,
    secoes=(),
    pasta=None,
    camada="nenhuma",
    confianca=0.0,
    justificativa=("Mais de um tipo de documento casou: precisa revisão humana.",),
    fontes=("TipoDocumento:TD-ESCRITURA", "TipoDocumento:TD-INSTRUMENTO-DOACAO"),
    candidatos=("TD-ESCRITURA", "TD-INSTRUMENTO-DOACAO"),
    abstencao="mais de um tipo de documento casou: precisa revisão humana",
)


def _no(driver: Driver, hash_: str) -> dict[str, Any]:
    registros, _, _ = driver.execute_query("MATCH (d:Documento {hash: $h}) RETURN d", h=hash_)
    return dict(registros[0]["d"])


async def test_proposta_grava_com_set_mais_e_preserva_o_extrator(
    driver: Driver, graph: GraphClient, ids: dict[str, str]
) -> None:
    assert await grafo.propor(graph, ids["hash"], propriedades(_proposta()))
    no = _no(driver, ids["hash"])
    assert no["tipo_codigo"] == "TD-DARF"
    assert no["secoes"] == [8, 12]
    assert no["pasta"] == "P-TESTE"
    assert no["classificacao_status"] == "proposto"
    assert no["classificacao_camada"] == "extrator"
    assert no["classificacao_fontes"] == [
        "TipoDocumento:TD-DARF",
        *(f"SecaoDeclaracao:{n}" for n in (8, 12)),
    ]
    assert "classificado_em" in no
    assert (no["tipo_extraido"], no["extracao_status"]) == ("TD-DARF", "ok")  # do Garimpo, fica


async def test_documento_fora_da_ingestao_nao_e_tocado(
    driver: Driver, graph: GraphClient, ids: dict[str, str]
) -> None:
    assert not await grafo.propor(graph, ids["hash_80"], propriedades(_proposta()))
    no = _no(driver, ids["hash_80"])
    assert no["tipo_codigo"] == "TD-DECLARACAO-ANTERIOR"
    assert "classificacao_status" not in no
    assert await grafo.ler(graph, ids["id_80"]) is None
    assert await grafo.confirmar(graph, ids["id_80"], "TD-DECLARACAO-ANTERIOR", [1], "c") is None


async def test_abstencao_tira_tipo_secoes_e_pasta_de_uma_proposta_anterior(
    driver: Driver, graph: GraphClient, ids: dict[str, str]
) -> None:
    await grafo.propor(graph, ids["hash"], propriedades(_proposta()))
    assert await grafo.propor(graph, ids["hash"], propriedades(ABSTENCAO))
    no = _no(driver, ids["hash"])
    assert no["classificacao_status"] == "abstencao"
    assert "tipo_codigo" not in no
    assert "secoes" not in no
    assert "pasta" not in no
    assert no["classificacao_candidatos"] == ["TD-ESCRITURA", "TD-INSTRUMENTO-DOACAO"]
    lido = await grafo.ler(graph, ids["id"])
    assert lido is not None
    assert (lido["status"], lido["secoes"], lido["tipo_codigo"]) == ("abstencao", [], None)


async def test_confirmacao_so_da_proposta_que_o_consultor_viu(
    driver: Driver, graph: GraphClient, ids: dict[str, str]
) -> None:
    await grafo.propor(graph, ids["hash"], propriedades(_proposta()))
    assert await grafo.confirmar(graph, ids["id"], "TD-DARF", [8], "consultora") == (
        False,
        "proposto",
    )
    assert "confirmado_por" not in _no(driver, ids["hash"])
    assert await grafo.confirmar(graph, ids["id"], "TD-DARF", [8, 12], "consultora") == (
        True,
        "confirmado",
    )
    no = _no(driver, ids["hash"])
    assert no["confirmado_por"] == "consultora"
    assert "confirmado_em" in no
    # confirmada, a proposta não muda mais: reprocessar não desfaz a decisão
    assert not await grafo.propor(graph, ids["hash"], propriedades(_proposta("TD-RELACAO-DARFS")))
    assert _no(driver, ids["hash"])["tipo_codigo"] == "TD-DARF"
    assert await grafo.confirmar(graph, ids["id"], "TD-DARF", [8, 12], "outra") == (
        False,
        "confirmado",
    )


async def test_abstencao_nao_se_confirma(
    driver: Driver, graph: GraphClient, ids: dict[str, str]
) -> None:
    await grafo.propor(graph, ids["hash"], propriedades(ABSTENCAO))
    assert await grafo.confirmar(graph, ids["id"], "TD-ESCRITURA", [11], "c") == (
        False,
        "abstencao",
    )


async def test_correcao_guarda_a_proposta_original_uma_vez(
    driver: Driver, graph: GraphClient, ids: dict[str, str]
) -> None:
    assert not await grafo.corrigir(
        graph, ids["id"], tipo_codigo="TD-DARF", secoes=[8], pasta=None, usuario="c"
    )  # ainda não classificado
    await grafo.propor(graph, ids["hash"], propriedades(_proposta()))
    assert await grafo.corrigir(
        graph, ids["id"], tipo_codigo="TD-DARF", secoes=[8], pasta="P-TESTE", usuario="c1"
    )
    assert await grafo.corrigir(
        graph, ids["id"], tipo_codigo="TD-RELACAO-DARFS", secoes=[8], pasta=None, usuario="c2"
    )
    no = _no(driver, ids["hash"])
    assert (no["tipo_codigo"], no["secoes"], no["classificacao_status"]) == (
        "TD-RELACAO-DARFS",
        [8],
        "corrigido",
    )
    assert (no["tipo_proposto"], no["secoes_propostas"]) == ("TD-DARF", [8, 12])
    assert no["confirmado_por"] == "c2"
    assert "pasta" not in no  # o tipo corrigido não tem pasta cadastrada
    assert no["classificacao_camada"] == "extrator"  # a camada da proposta fica, para a métrica


async def test_metrica_de_aceite_le_as_decisoes_do_grafo(
    graph: GraphClient, ids: dict[str, str], driver: Driver
) -> None:
    await grafo.propor(graph, ids["hash"], propriedades(_proposta()))
    await grafo.corrigir(
        graph, ids["id"], tipo_codigo="TD-DARF", secoes=[8], pasta="P-TESTE", usuario="c"
    )
    minhas = [r for r in await grafo.decisoes(graph) if r["tipo_proposto"] == "TD-DARF"]
    m = aceite.medir(aceite.decisao(r) for r in minhas)
    assert (m.decididos, m.com_proposta, m.tipo_aceito, m.aceite_estrito) == (1, 1, 1, 0)
