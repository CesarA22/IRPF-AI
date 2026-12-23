"""Etapa de embeddings (#10 parte 2) num Neo4j 5 real: índice vetorial da migração, gravação
pelo plano, rota vetorial e idempotência. Gateway FALSO, dimensão pequena, dados SINTÉTICOS."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from typing import Any

import pytest
from neo4j import AsyncGraphDatabase, GraphDatabase
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import MigrationContext, apply_migrations
from irpf_ai.llm.fake import FakeLLMGateway
from irpf_ai.pipelines import embeddings as emb
from irpf_ai.pipelines.carga_remota import executar
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

DIM, MODELO = 8, "modelo-teste"
CHAVE = SecretStr("chave-de-teste-dos-embeddings-" + "i" * 32)
TEXTOS = {
    "trecho-poupanca": "A poupança é declarada pelo saldo em 31 de dezembro.",
    "trecho-imovel": "O imóvel entra pelo custo de aquisição, sem atualizar o valor.",
    "trecho-darf": "O DARF do carnê-leão tem o código 0190.",
}


def _pseudo(texto: str) -> str:
    return pseudonimizar_texto(texto, CHAVE)


@pytest.fixture
async def grafo(neo4j_exclusivo: Neo4jConn) -> AsyncIterator[tuple[GraphClient, Any]]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    client = GraphClient(AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth),
                         database="neo4j", query_timeout_s=10)  # fmt: skip
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        await apply_migrations(client, MigrationContext(embedding_dimensions=DIM))
        for chave, texto in TEXTOS.items():
            d.execute_query("CREATE (:Trecho:Normativo {id: $id, texto: $t, versao_carga: 'v-outra',"
                            " carga: 'carga-outra'})", {"id": chave, "t": texto})  # fmt: skip
        d.execute_query(
            "CREATE (:TipoItem:Normativo {codigo: 'TI-X', nome: 'Conta', descricao: 'Aplicação'})"
        )
        yield client, d
        d.execute_query("MATCH (n) DETACH DELETE n")
    await client.close()


def _executar(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username,
                    senha=conn.password, banco="neo4j")  # fmt: skip


async def _rodada(conn: Neo4jConn, gateway: FakeLLMGateway) -> tuple[list[Any], dict[str, Any]]:
    leitura = _executar(conn, emb.plano_leitura("test"))
    lista, contagem = emb.pendentes(leitura["resultados"], modelo=MODELO, dimensoes=DIM,
                                    pseudonimizar=_pseudo)  # fmt: skip
    pares, _ = await emb.vetorizar(gateway, lista, dimensoes=DIM)
    for p in emb.planos_gravacao(pares, ambiente="test", modelo=MODELO, dimensoes=DIM, lote=2):
        _executar(conn, p)
    return pares, contagem


async def test_grava_consulta_pela_rota_vetorial_e_nao_revetoriza(
    neo4j_exclusivo: Neo4jConn, grafo: tuple[GraphClient, Any]
) -> None:
    _, driver = grafo
    gateway = FakeLLMGateway(embedding_dimensions=DIM)
    pares, contagem = await _rodada(neo4j_exclusivo, gateway)
    assert (len(pares), contagem["Trecho"]["pendentes"], contagem["TipoItem"]["pendentes"]) == (
        4,
        3,
        1,
    )
    # a rota vetorial: o vetor do texto (pseudonimizado) do trecho da poupança acha ele primeiro
    vetor = gateway._vector(_pseudo(TEXTOS["trecho-poupanca"]))
    rota = _executar(neo4j_exclusivo, emb.plano_rota("test", vetor, k=3))["resultados"]["trechos"]
    assert rota[0]["id"] == "trecho-poupanca"
    assert rota[0]["score"] > 0.99
    # a carga dona dos trechos não muda
    registros, _, _ = driver.execute_query(
        "MATCH (n:Trecho) RETURN collect(DISTINCT n.versao_carga) AS v, collect(DISTINCT n.carga) AS c"
    )
    assert (registros[0]["v"], registros[0]["c"]) == (["v-outra"], ["carga-outra"])
    # segunda rodada: nada pendente e o gateway não é chamado
    chamadas = len(gateway.calls)
    pares, contagem = await _rodada(neo4j_exclusivo, gateway)
    assert (pares, contagem["Trecho"]["em_dia"], len(gateway.calls)) == ([], 3, chamadas)
    # um texto alterado: só ele é revetorizado
    driver.execute_query("MATCH (n:Trecho {id: 'trecho-darf'}) SET n.texto = n.texto + ' Revisto.'")
    pares, _ = await _rodada(neo4j_exclusivo, gateway)
    assert [p.chave for p, _ in pares] == ["trecho-darf"]


async def test_chave_ausente_aborta_o_lote_sem_gravar(
    neo4j_exclusivo: Neo4jConn, grafo: tuple[GraphClient, Any]
) -> None:
    from irpf_ai.pipelines.carga_remota import ColisaoError

    _, driver = grafo
    falso = emb.Pendente("Trecho", "trecho-que-nao-existe", "texto", "h")
    plano = emb.planos_gravacao([(falso, [0.1] * DIM)], ambiente="test", modelo=MODELO,
                                dimensoes=DIM)[0]  # fmt: skip
    with pytest.raises(ColisaoError):
        _executar(neo4j_exclusivo, plano)
    registros, _, _ = driver.execute_query(
        "MATCH (n:Trecho) WHERE n.embedding IS NOT NULL RETURN count(n) AS n"
    )
    assert registros[0]["n"] == 0


async def test_indice_de_outra_dimensao_aborta_e_preserva_os_vetores(
    neo4j_exclusivo: Neo4jConn, grafo: tuple[GraphClient, Any]
) -> None:
    """Revisão do Lince (#195, item 4): a configuração local com outra dimensão que a do
    índice do destino aborta na leitura, antes do provedor; os vetores e hashes ficam."""
    _, driver = grafo
    await _rodada(neo4j_exclusivo, FakeLLMGateway(embedding_dimensions=DIM))
    antes, _, _ = driver.execute_query(
        "MATCH (n:Trecho) RETURN n.id AS id, n.embedding_hash AS h, size(n.embedding) AS d ORDER BY id"
    )
    leitura = _executar(neo4j_exclusivo, emb.plano_leitura("test"))["resultados"]
    emb.conferir_indices(leitura["indices"], DIM)  # a configuração certa passa
    gateway = FakeLLMGateway(embedding_dimensions=DIM // 2)
    with pytest.raises(emb.IndiceError):
        emb.conferir_indices(leitura["indices"], DIM // 2)
    assert gateway.calls == []
    depois, _, _ = driver.execute_query(
        "MATCH (n:Trecho) RETURN n.id AS id, n.embedding_hash AS h, size(n.embedding) AS d ORDER BY id"
    )
    assert [dict(r) for r in depois] == [dict(r) for r in antes]
    assert {r["d"] for r in depois} == {DIM}
