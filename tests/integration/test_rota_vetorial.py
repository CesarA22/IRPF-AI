"""Rota vetorial (#200) no índice real: status em cada elo, vigência, nota mínima e releitura.
Dados SINTÉTICOS, gateway falso e vetores de 8 dimensões com o cosseno escolhido no teste."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import Any, LiteralString

import pytest
from fastapi.testclient import TestClient
from neo4j import AsyncGraphDatabase, GraphDatabase
from pydantic import SecretStr

from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheExplicacao
from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes import vetorial
from irpf_ai.agents.composicao import compor
from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    DoneEvent,
    StatusEvent,
)
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import MigrationContext, apply_migrations
from irpf_ai.llm.fake import FakeLLMGateway
from tests.conftest import liberar_sessao
from tests.integration.conftest import Neo4jConn, migrar_com_conta
from tests.unit.agents.test_agente import RedisFalso
from tests.unit.agents.test_escolha_estavel import SIM, Indeciso, Rota
from tests.unit.agents.test_vetorial import selecao

pytestmark = pytest.mark.integration

DIM, PERGUNTA = 8, "Posso abater a despesa sintética?"
# Dispositivo, fonte dele, trecho, fonte do trecho e as três relações.
ELOS = ("d", "f", "t", "g", "p", "c", "o")

# O índice da migração é quantizado, e com 8 dimensões a nota erra até 0,13, conforme os vetores
# caem nos segmentos: no CI, a 0,60 passou do mínimo de 0,70. Sem a quantização a nota é exata.
INDICE = """
CREATE VECTOR INDEX trecho_embedding FOR (t:Trecho) ON (t.embedding) OPTIONS {indexConfig: {
  `vector.dimensions`: 8, `vector.similarity_function`: 'cosine',
  `vector.quantization.enabled`: false}}
"""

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
        d.execute_query("DROP INDEX trecho_embedding IF EXISTS")
        d.execute_query(INDICE)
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
    assert linhas[0]["score"] == pytest.approx(0.98, abs=1e-4)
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
        pseudonimizar=lambda t: t, restante_s=lambda: 8.0, cache_ttl_s=60,
    )  # fmt: skip

    # O que chega à leitura é o do ano-calendário 2025, não o que só vale no exercício.
    aprovados, propostos = (c.variables["textos"] for c in gateway.calls_for("agente.selecao"))
    lidos = [x.split("“")[1].split("”")[0] for x in str(aprovados).split("\n\n")]
    assert lidos == ["Regra dois-trechos", "Regra de-2025", "Regra no-limite"]
    assert "Regra de-2026" not in str(propostos)
    aprovado, proposto = r.resultado.fatos
    assert aprovado.texto == "Manual sintético, “Regra dois-trechos”:\n“Um.\nDois.”"
    assert (aprovado.sinalizacoes, proposto.sinalizacoes) == ([], ["proposto"])

    async def confere() -> tuple[bool, list[str]]:
        citadas = [t.ref for t in r.citados]
        relidos = await vetorial.reler(Consultas(grafo, timeout_s=10), citadas)
        passo = vetorial.citacao_literal(r, relidos)
        return passo.ok, passo.refs

    assert await confere() == (True, [])
    # O grafo mudou entre a busca e a conferência: a citação não vale mais.
    for no, campo, novo in (
        ("(n:Dispositivo {id: 'dois-trechos'})", "texto", "Um.\nDois. Mas não em 2025."),
        ("(n:Dispositivo {id: 'dois-trechos'})", "referencia", "Regra dois-trechos REVOGADA"),
        ("(n:Dispositivo {id: 'dois-trechos'})", "ano_fim", 2024),
        ("(n:Fonte {id: 'f-dois-trechos'})", "titulo", "Manual sintético REVOGADO"),
    ):
        with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth(neo4j_exclusivo)) as d:
            [antes] = d.execute_query(f"MATCH {no} RETURN n.{campo}").records[0]
            troca = f"MATCH {no} SET n.{campo} = $valor"
            d.execute_query(troca, valor=novo)
            assert await confere() == (False, ["Dispositivo:dois-trechos"]), campo
            d.execute_query(troca, valor=antes)
    assert await confere() == (True, [])


# Cada elo do primeiro texto da busca, para trocar o status dele no grafo.
ONDE: dict[str, LiteralString] = {
    "d": "MATCH (x:Dispositivo {id: $d})",
    "f": "MATCH (x:Fonte {id: $f})",
    "t": "MATCH (x:Trecho {id: 'dois-trechos-t1'})",
    "g": "MATCH (x:Fonte {id: 'g-dois-trechos'})",
    "p": "MATCH (:Dispositivo {id: $d})-[x:PERTENCE_A]->()",
    "c": "MATCH (:Dispositivo {id: $d})-[x:FROM_CHUNK]->({id: 'dois-trechos-t1'})",
    "o": "MATCH ({id: 'dois-trechos-t1'})-[x:FROM_DOCUMENT]->()",
}


class Conversa:
    """O agente e o gateway de verdade, cada um com o seu cache, e quem muda o grafo por fora."""

    def __init__(self, grafo: GraphClient, settings: Settings, conn: Neo4jConn, rota: Rota) -> None:
        ligada = {"openai_embedding_model": "modelo-de-vetores", "agent_query_timeout_s": 10}
        self.redis, self.provedor = RedisFalso(), rota.provedor
        self.agente = AgenteRespostas(
            grafo, settings.model_copy(update=ligada), gateway=rota.gateway,
            cache=CacheExplicacao(self.redis, ttl_s=600),
        )  # fmt: skip
        self.conn = conn
        self.d, self.f = "dois-trechos", "f-dois-trechos"
        self.mudar("CREATE (:CargaControle {id: 'sintetica', versao_carga: 'v1'})")

    def mudar(self, cypher: LiteralString, **params: Any) -> list[Any]:
        """Roda por fora do agente. Devolve a primeira coluna."""
        with GraphDatabase.driver(self.conn.uri, auth=auth(self.conn)) as d:
            return [r[0] for r in d.execute_query(cypher, **params).records]

    def status(self, elo: str, valor: str | None) -> None:
        self.mudar(ONDE[elo] + " SET x.status = $valor", valor=valor, d=self.d, f=self.f)

    def da_receita(self, texto: str) -> None:
        """O primeiro texto da busca passa a ser de fonte pública."""
        self.mudar(
            "MATCH (x:Dispositivo {id: $d})-[:PERTENCE_A]->(f) "
            "SET x.id = 'rfb:dois-trechos', x.texto = $texto, f.id = 'rfb:manual'",
            d=self.d, texto=texto,
        )  # fmt: skip
        self.d, self.f = "rfb:dois-trechos", "rfb:manual"

    async def perguntar(self, ao_verificar: Callable[[], None] | None = None) -> AnswerResult:
        """`ao_verificar` muda o grafo depois da leitura do modelo e antes da releitura."""
        pedido = AnswerRequest(question=PERGUNTA, conversation_id="c", history=[], request_id="r",
                               deadline=time.monotonic() + 20)  # fmt: skip
        eventos = []
        async for evento in self.agente.answer(pedido):
            eventos.append(evento)
            if isinstance(evento, StatusEvent) and evento.stage == "verificando" and ao_verificar:
                ao_verificar()
        await self.agente.aguardar_segundo_plano()
        assert isinstance(eventos[-1], DoneEvent)
        r = eventos[-1].result
        assert (r.cache.hit, self.redis.dados) == (False, {})
        return r


@pytest.fixture
async def conversa(
    grafo: GraphClient, settings: Settings, neo4j_exclusivo: Neo4jConn
) -> AsyncIterator[Conversa]:
    rota = Rota(settings, Indeciso([selecao("A")], [SIM]))
    rota.gateway.embed = gateway_falso().embed  # o vetor escolhido no teste
    yield Conversa(grafo, settings, neo4j_exclusivo, rota)
    await rota.fechar()


async def test_o_agente_responde_e_se_cala_com_o_grafo_de_verdade(conversa: Conversa) -> None:
    r = await conversa.perguntar()
    assert (r.abstained, r.route, r.confidence) == (False, ["vetorial"], 0.9)
    assert [c.sinalizacoes for c in r.claims] == [[], ["proposto"]]
    assert {c.ref: c.status for c in r.citations} == {
        "Consulta:1": None, "Dispositivo:dois-trechos": "aprovado",
        "Fonte:f-dois-trechos": "aprovado", "Dispositivo:proposto-c": "aprovado",
        "Fonte:f-proposto-c": "aprovado",
    }  # fmt: skip

    # Sem nenhum aprovado, o texto só aparece dentro da abstenção.
    conversa.mudar("MATCH (d:Dispositivo) SET d.status = 'proposto'")
    r = await conversa.perguntar()
    assert (r.abstained, r.abstention_reason) == (True, "fonte_nao_aprovada")
    assert [c.sinalizacoes for c in r.claims] == [["proposto"]]
    assert "que o escritório ainda não aprovou: Manual sintético" in r.answer

    # Ambiente sem o índice (ex.: antes da carga): abstenção com o motivo, e não erro.
    conversa.mudar("DROP INDEX trecho_embedding")
    r = await conversa.perguntar()
    assert (r.abstained, r.abstention_reason, r.claims) == (True, "sem_contexto", [])
    assert "não consegui consultar os textos de orientação agora" in r.answer


@pytest.mark.parametrize("elo", ELOS)
async def test_status_que_muda_no_grafo_vale_na_mesma_resposta(
    conversa: Conversa, elo: str
) -> None:
    """Entre a leitura do modelo e a releitura, e de uma pergunta para a outra, sem carga nova."""
    for status in ("rejeitado", "proposto", None):
        r = await conversa.perguntar(ao_verificar=partial(conversa.status, elo, status))
        assert r.abstained, status
        assert "Regra dois-trechos" not in r.answer, status

        # Ida e volta: quem vale é o status de agora, e não o de uma resposta guardada. Na segunda
        # volta o modelo já leu tudo: a escolha é a guardada, e o status continua o do grafo.
        lidas = []
        for _ in range(2):
            for agora, primeiro in ((status, "de-2025"), ("aprovado", "dois-trechos")):
                conversa.status(elo, agora)
                r = await conversa.perguntar()
                assert r.claims[0].citacoes[1] == f"Dispositivo:{primeiro}", (status, agora)
                assert r.claims[0].sinalizacoes == [], (status, agora)
            lidas.append(len(conversa.provedor.leituras))
        assert lidas[0] == lidas[1] > 0, status


async def test_o_link_publico_so_mostra_a_citacao_que_o_grafo_ainda_confirma(
    conversa: Conversa, postgres_isolado: Settings
) -> None:
    """#267: o mesmo link, relido a cada mudança do grafo. A pergunta faz de "despesa" e de
    "sintética" ecos de nome, e a máscara os trocaria na citação."""
    texto = "A Despesa Sintética abate.\nDespesa sem nota, não."
    conversa.da_receita(texto)
    resultado = await conversa.perguntar()
    citacao = compor(resultado.claims[:1])
    assert texto.replace("\n", "  \n  ") in citacao

    class Pronto:
        async def answer(self, _: AnswerRequest) -> AsyncIterator[AgentEvent]:
            yield DoneEvent(result=resultado)

    await asyncio.to_thread(migrar_com_conta, postgres_isolado)  # abre o próprio laço
    neo4j = {"uri": conversa.conn.uri, "username": conversa.conn.username,
             "password": SecretStr(conversa.conn.password)}  # fmt: skip
    ajustes = postgres_isolado.model_copy(update={f"neo4j_{k}": v for k, v in neo4j.items()})
    app = create_app(ajustes, answer_agent=Pronto(), chat_memory=NoMemory(), chat_audit=NoAudit())
    with TestClient(liberar_sessao(app)) as cliente:
        turno = cliente.post("/v1/chat", json={"question": PERGUNTA})
        assert turno.status_code == 200, turno.text
        criar = f"/v1/conversas/{turno.headers['x-conversation-id']}/compartilhar"
        link = f"/v1/compartilhados/{cliente.post(criar).json()['token']}"

        def confere(quando: object, *, citada: bool, painel: bool) -> None:
            """O que não sai inteiro sai sem nenhuma das palavras que são eco."""
            mensagem = cliente.get(link).json()["mensagens"][1]
            [publicado] = [
                c["texto"] for c in mensagem["citacoes"] if c["ref"].endswith("rfb:dois-trechos")
            ]
            assert (citacao in mensagem["conteudo"], publicado == texto) == (citada, painel), quando
            ecos = ("espesa" in mensagem["conteudo"], "espesa" in publicado)
            assert ecos == (citada, painel), quando

        confere("sem mudança", citada=True, painel=True)
        for elo in ELOS:
            for status in ("rejeitado", "proposto", None):
                conversa.status(elo, status)
                confere((elo, status), citada=False, painel=False)
                conversa.status(elo, "aprovado")
                confere((elo, "aprovado"), citada=True, painel=True)
        no, fonte = "(n:Dispositivo {id: 'rfb:dois-trechos'})", "(n:Fonte {id: 'rfb:manual'})"
        # Cada trecho tem o seu hash: se só o rótulo muda, o texto do nó continua confirmado.
        for alvo, campo, novo, painel in (
            (no, "texto", f"{texto} Salvo em 2027.", False), (no, "referencia", "Regra REVOGADA", True),
            (fonte, "titulo", "Outro manual", True), (fonte, "tipo", "manual_interno", False),
            (no, "id", "cp:dois-trechos", False), (fonte, "id", "cp:manual", False),
        ):  # fmt: skip
            [antes] = conversa.mudar(f"MATCH {alvo} RETURN n.{campo}")
            conversa.mudar(f"MATCH {alvo} SET n.{campo} = $novo", novo=novo)
            confere((alvo, campo), citada=False, painel=painel)
            alterado = alvo.replace("rfb:", "cp:") if campo == "id" else alvo
            conversa.mudar(f"MATCH {alterado} SET n.{campo} = $antes", antes=antes)
            confere((alvo, "de volta"), citada=True, painel=True)
