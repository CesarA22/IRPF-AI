"""Rota vetorial (#200) no índice real: status em cada elo, vigência, nota mínima e releitura.
Dados SINTÉTICOS, gateway falso e vetores de 8 dimensões com o cosseno escolhido no teste."""

import time
from collections.abc import AsyncIterator
from typing import Any, LiteralString

import pytest
from neo4j import AsyncGraphDatabase, GraphDatabase

from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheRespostas
from irpf_ai.agents.answer.context import Consultas, resolver_refs
from irpf_ai.agents.answer.routes import vetorial
from irpf_ai.agents.contract import AnswerRequest, AnswerResult, DoneEvent
from irpf_ai.core.config import Settings
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import MigrationContext, apply_migrations
from irpf_ai.llm.fake import FakeLLMGateway
from tests.integration.conftest import Neo4jConn
from tests.unit.agents.test_agente import RedisFalso

pytestmark = pytest.mark.integration

DIM, PERGUNTA = 8, "Posso abater a despesa sintética?"
# Dispositivo, fonte dele, trecho, fonte do trecho e as três relações.
ELOS = ("d", "f", "t", "g", "p", "c", "o")

CRIA = """
UNWIND $casos AS x
CREATE (f:Fonte:Normativo {id: 'f-' + x.id, titulo: 'Manual sintético', tipo: 'manual_oficial',
                           status: x.f})
CREATE (d:Dispositivo:Normativo {id: x.id, referencia: 'Regra ' + x.id, texto: x.texto,
                                 status: x.d, ano_inicio: x.de, ano_fim: x.ate})
CREATE (d)-[:PERTENCE_A {status: x.p}]->(f)
CREATE (g:Fonte:Normativo {id: 'g-' + x.id, titulo: 'Origem do trecho', status: x.g})
WITH x, d, g UNWIND range(0, size(x.scores) - 1) AS i
CREATE (t:Trecho:Normativo {id: x.id + '-t' + i, status: x.t, texto: split(x.texto, '\\n')[i]})
CREATE (d)-[:FROM_CHUNK {status: x.c}]->(t)
FOREACH (_ IN CASE WHEN x.origem THEN [1] ELSE [] END |
  CREATE (t)-[:FROM_DOCUMENT {status: x.o}]->(g))
WITH t, x.scores[i] AS nota WITH t, 2 * nota - 1 AS cosseno
CALL db.create.setNodeVectorProperty(
  t, 'embedding', [cosseno, sqrt(1 - cosseno * cosseno), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
"""


def caso(chave: str, *scores: float, **campos: Any) -> dict[str, Any]:
    base = dict.fromkeys(ELOS, "aprovado") | {"de": None, "ate": None, "origem": True}
    return base | {"id": chave, "scores": scores, "texto": "Um.\nDois."} | campos


CASOS = [
    caso("dois-trechos", 0.85, 0.98),
    # O ano da carga é o ano-calendário: a declaração de 2026 é a de 2025.
    caso("de-2025", 0.90, de=2025, ate=2025),
    caso("ate-2024", 0.99, ate=2024),
    caso("de-2026", 0.99, de=2026, ate=2026),
    # Folga nos limites: o índice é quantizado, e com 8 dimensões a nota erra na 2ª casa.
    caso("longe", 0.60),
    caso("no-limite", 0.75),
    *(caso(f"rejeitado-{elo}", 0.98, **{elo: "rejeitado"}) for elo in ELOS),
    *(caso(f"proposto-{elo}", 0.80, **{elo: "proposto"}) for elo in ELOS),
    *(caso(f"sem-status-{elo}", 0.80, **{elo: None}) for elo in ELOS),
    caso("sem-origem", 0.80, origem=False),
]


def auth(conn: Neo4jConn) -> tuple[str, str]:
    return conn.username, conn.password


@pytest.fixture
async def grafo(neo4j_exclusivo: Neo4jConn) -> AsyncIterator[GraphClient]:
    driver = AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth(neo4j_exclusivo))
    client = GraphClient(driver, database="neo4j", query_timeout_s=10)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth(neo4j_exclusivo)) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        await apply_migrations(client, MigrationContext(embedding_dimensions=DIM))
        d.execute_query(CRIA, casos=CASOS)
        d.execute_query("CALL db.awaitIndexes(60)")
        yield client
        d.execute_query("MATCH (n) DETACH DELETE n")
    await client.close()


async def test_o_nao_rejeitado_volta_com_o_status_do_pior_elo(
    grafo: GraphClient,
) -> None:
    vetor = [1.0] + [0.0] * (DIM - 1)
    params = {"vizinhos": 40, "vetor": vetor, "score_minimo": 0.70, "ano": 2025}

    linhas, _ = await Consultas(grafo, timeout_s=10).ler(vetorial.CYPHER, params)
    por_id = {str(x["dispositivo"]["id"]): x for x in linhas if isinstance(x["dispositivo"], dict)}

    propostos = [f"{motivo}-{elo}" for motivo in ("proposto", "sem-status") for elo in ELOS]
    propostos.append("sem-origem")
    assert list(por_id) == ["dois-trechos", "de-2025", *sorted(propostos), "no-limite"]
    # Um dispositivo por linha, com a melhor nota entre os trechos dele.
    assert linhas[0]["score"] == pytest.approx(0.98, abs=0.03)
    assert por_id["de-2025"]["elos"] == ["aprovado"]
    for chave in propostos:
        elos = por_id[chave]["elos"]
        assert isinstance(elos, list), chave
        assert sorted(map(str, elos)) == ["aprovado", "proposto"], chave


def gateway_falso() -> FakeLLMGateway:
    """Aponta o primeiro texto de cada leitura, e o juiz concorda."""
    parecer = {"citacao": "A", "caso_da_regra": "o sintético", "responde": True}
    escolha = {"situacao": "responde", "textos": ["A"]}
    return FakeLLMGateway(
        {"agente.selecao": escolha, "agente.pertinencia": {"pareceres": [parecer]}},
        embedding_dimensions=DIM, vectors={PERGUNTA: [1.0] + [0.0] * (DIM - 1)},
    )  # fmt: skip


async def test_da_pergunta_a_citacao_conferida_no_no_relido(
    grafo: GraphClient, neo4j_exclusivo: Neo4jConn
) -> None:
    gateway = gateway_falso()

    r = await vetorial.buscar(
        gateway, Consultas(grafo, timeout_s=10), pergunta=PERGUNTA,
        pseudonimizar=lambda t: t, restante_s=lambda: 8.0,
    )  # fmt: skip

    # O que chega à leitura é o do ano-calendário 2025, não o que só vale no exercício.
    aprovados, propostos = (c.variables["textos"] for c in gateway.calls_for("agente.selecao"))
    lidos = [x.split("“")[1].split("”")[0] for x in str(aprovados).split("\n\n")]
    assert lidos == ["Regra dois-trechos", "Regra de-2025", "Regra no-limite"]
    assert "Regra de-2026" not in str(propostos)
    aprovado, proposto = r.resultado.fatos
    assert aprovado.texto == "Manual sintético, “Regra dois-trechos”:\n“Um.\nDois.”"
    assert (aprovado.sinalizacoes, proposto.sinalizacoes) == ([], ["proposto"])
    refs = [x for f in r.resultado.fatos for x in f.citacoes]

    async def confere() -> tuple[bool, list[str]]:
        itens = await resolver_refs(grafo, refs, timeout_s=10)
        passo = vetorial.citacao_literal(r, itens)
        assert passo is not None
        return passo.ok, passo.refs

    assert await confere() == (True, [])
    # O grafo mudou entre a busca e a conferência: a citação não vale mais.
    for no, campo, novo in (
        ("(n:Dispositivo {id: 'dois-trechos'})", "texto", "Um.\nDois. Mas não em 2025."),
        ("(n:Dispositivo {id: 'dois-trechos'})", "referencia", "Regra dois-trechos REVOGADA"),
        ("(n:Fonte {id: 'f-dois-trechos'})", "titulo", "Manual sintético REVOGADO"),
    ):
        with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth(neo4j_exclusivo)) as d:
            [antes] = d.execute_query(f"MATCH {no} RETURN n.{campo}").records[0]
            troca = f"MATCH {no} SET n.{campo} = $valor"
            d.execute_query(troca, valor=novo)
            assert await confere() == (False, ["Dispositivo:dois-trechos"]), campo
            d.execute_query(troca, valor=antes)
    assert await confere() == (True, [])


async def test_o_agente_responde_e_se_cala_com_o_grafo_de_verdade(
    grafo: GraphClient, settings: Settings, neo4j_exclusivo: Neo4jConn
) -> None:
    ligada = {"openai_embedding_model": "modelo-de-vetores", "agent_query_timeout_s": 10}
    adiantado = 0.0
    agente = AgenteRespostas(
        grafo, settings.model_copy(update=ligada), gateway=gateway_falso(),
        cache=CacheRespostas(RedisFalso(), ttl_s=600), relogio=lambda: time.monotonic() + adiantado,
    )  # fmt: skip

    async def perguntar() -> AnswerResult:
        nonlocal adiantado
        adiantado += 61  # a versão do grafo é lida no máximo a cada 60 s
        pedido = AnswerRequest(question=PERGUNTA, conversation_id="c", history=[], request_id="r",
                               deadline=time.monotonic() + adiantado + 20)  # fmt: skip
        eventos = [e async for e in agente.answer(pedido)]
        await agente.aguardar_segundo_plano()
        assert isinstance(eventos[-1], DoneEvent)
        return eventos[-1].result

    def mudar(cypher: LiteralString) -> None:
        with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth(neo4j_exclusivo)) as d:
            d.execute_query(cypher)

    mudar("CREATE (:CargaControle {id: 'sintetica', versao_carga: 'v1'})")
    r = await perguntar()
    assert (r.abstained, r.route, r.confidence) == (False, ["vetorial"], 0.9)
    assert [c.sinalizacoes for c in r.claims] == [[], ["proposto"]]
    assert {c.ref: c.status for c in r.citations} == {
        "Consulta:1": None, "Dispositivo:dois-trechos": "aprovado",
        "Fonte:f-dois-trechos": "aprovado", "Dispositivo:proposto-c": "aprovado",
        "Fonte:f-proposto-c": "aprovado",
    }  # fmt: skip

    # Rejeitado no grafo, sem carga nova: a resposta guardada não o mostra mais, nem quando a
    # rejeição está na relação.
    assert (await perguntar()).cache.hit
    mudar("MATCH (d:Dispositivo {id: 'dois-trechos'}) SET d.status = 'rejeitado'")
    r = await perguntar()
    assert (r.cache.hit, r.claims[0].citacoes[1]) == (False, "Dispositivo:de-2025")
    assert (await perguntar()).cache.hit
    mudar("MATCH ({id: 'de-2025'})-[r:PERTENCE_A]->() SET r.status = 'rejeitado'")
    r = await perguntar()
    assert (r.cache.hit, r.claims[0].citacoes[1]) == (False, "Dispositivo:no-limite")

    # Sem nenhum aprovado, o texto só aparece dentro da abstenção.
    mudar("MATCH (d:Dispositivo) SET d.status = 'proposto'")
    r = await perguntar()
    assert (r.abstained, r.abstention_reason) == (True, "fonte_nao_aprovada")
    assert [c.sinalizacoes for c in r.claims] == [["proposto"]]
    assert "que o escritório ainda não aprovou: Manual sintético" in r.answer

    # Ambiente sem o índice (ex.: antes da carga): abstenção com o motivo, e não erro.
    mudar("DROP INDEX trecho_embedding")
    r = await perguntar()
    assert (r.abstained, r.abstention_reason, r.claims) == (True, "sem_contexto", [])
    assert "não consegui consultar os textos de orientação agora" in r.answer
