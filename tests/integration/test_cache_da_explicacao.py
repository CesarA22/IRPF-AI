"""O cache da explicação contra um Neo4j e um Redis de verdade (#277).

A ferramenta consulta o grafo em toda pergunta, e a prosa só volta com os mesmos fatos. Por isso nenhuma
escrita precisa avisar o cache. `TABELA` tem uma escrita por ferramenta, e a ferramenta nova que não
estiver nela falha aqui. O LLM é falso, e os dados, sintéticos.
"""

import json
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any, LiteralString, NamedTuple

import pytest
from fastapi.testclient import TestClient
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase
from pydantic import SecretStr
from redis.asyncio import Redis

from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheExplicacao
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS
from irpf_ai.agents.contract import AnswerRequest, AnswerResult, DoneEvent
from irpf_ai.api import app as api
from irpf_ai.api.chat_service import NoAudit, NoConversas, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeCall, FakeLLMGateway
from tests.conftest import liberar_sessao
from tests.integration.conftest import Neo4jConn
from tests.integration.test_ferramentas_grafo import (
    ART25,
    CRIAR_SINTETICOS,
    GRAFO,
    SINTETICOS,
    Leitor,
)

pytestmark = pytest.mark.integration


class Linha(NamedTuple):
    pergunta: str
    # Muda algo que a ferramenta lê, sem carga nova. Com `$mudou` falso, volta ao que era.
    escrita: LiteralString
    # Acha em `x` um nó ou uma relação do Grafo 1 que ela lê. None: ela só lê o Grafo 2.
    elemento: LiteralString | None


TABELA = {
    "tipos_de_ativo_e_contribuintes": Linha(
        "Quais tipos de ativo existem e quais contribuintes os usam?",
        "MATCH (i:TesteFerramentas {id: 'IT-5'}) SET i.tipo_codigo = "
        "CASE WHEN $mudou THEN 'TI-PARTICIPACAO-SOCIETARIA' ELSE 'TI-IMOVEL' END",
        "MATCH (x:TesteFerramentas {codigo: 'TI-IMOVEL'})",
    ),
    "ranking_complexidade": Linha(
        "Quais são os 3 contribuintes mais complexos?",
        "MATCH (i:TesteFerramentas {id: 'IT-5'}) "
        "SET i.pais = CASE WHEN $mudou THEN 'US' ELSE 'BR' END",
        None,
    ),
    "documentos_exigidos": Linha(
        "Quais documentos são exigidos para imóveis?",
        "MATCH (t:TesteFerramentas {codigo: 'TD-ESCRITURA'}) "
        "SET t.nome = CASE WHEN $mudou THEN 'Escritura pública' ELSE 'Escritura' END",
        "MATCH (:TesteFerramentas {codigo: 'TI-IMOVEL'})-[x:EXIGE]->({codigo: 'TD-MATRICULA'})",
    ),
    "secoes_da_declaracao": Linha(
        "Quais as seções da declaração?",
        "MATCH (s:SecaoDeclaracao:TesteFerramentas {numero: 14}) SET s.em_escopo = $mudou",
        "MATCH (x:SecaoDeclaracao:TesteFerramentas {numero: 11})",
    ),
    "verificacoes": Linha(
        "Quais verificações existem?",
        "MATCH (v:TesteFerramentas {codigo: 'V02'}) SET v.regra = CASE WHEN $mudou "
        "THEN 'Todo bem precisa de documento do ano.' ELSE 'Todo bem precisa de documento.' END",
        "MATCH (:TesteFerramentas {codigo: 'V02'})-[x:CONFRONTA]->()",
    ),
    "base_da_verificacao": Linha(
        "O que fundamenta a V4?",
        f"MATCH (d:TesteFerramentas {{id: '{ART25}'}}) "
        "SET d.referencia = CASE WHEN $mudou THEN 'Art. 26' ELSE 'Art. 25' END",
        "MATCH (x:TesteFerramentas {codigo: 'V04'})",
    ),
    "itens_sem_documento": Linha(
        "O que falta no dossiê CT-001?",
        "MATCH (d:TesteFerramentas {hash: 'h-escritura'}) SET d.tipo_codigo = "
        "CASE WHEN $mudou THEN 'TD-CONTRATO-FINANCIAMENTO' ELSE 'TD-ESCRITURA' END",
        "MATCH (:TesteFerramentas {codigo: 'TI-PARTICIPACAO-SOCIETARIA'})-[x:EXIGE {grupo: 'G1'}]->()",
    ),
    "listar_dossies": Linha(
        "Quais são os dossiês disponíveis?",
        "MATCH (d:Dossie:TesteFerramentas {id: 'CT-003'}) "
        "SET d.status = CASE WHEN $mudou THEN 'concluido' ELSE 'em_analise' END",
        None,
    ),
    "declaracao_entregue": Linha(
        "Quais bens e direitos tem o CT-101?",
        "MATCH (s:Saldo:TesteFerramentas {id: 'SA-7'}) "
        "SET s.valor = CASE WHEN $mudou THEN 2000.0 ELSE 1000.0 END",
        None,
    ),
}
# A lista dos dossiês termina num dossiê que a escrita tira da lista: a prosa vai pelo total (#333).
PROSA_PELO_TOTAL = {TABELA["listar_dossies"].pergunta}


def test_toda_ferramenta_esta_na_tabela() -> None:
    assert set(TABELA) == set(FERRAMENTAS)


@pytest.fixture
def grafo(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    """O grafo sintético inteiro, novo a cada teste, num Neo4j só deste módulo."""
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as driver:
        driver.execute_query(GRAFO)
        yield driver
        driver.execute_query("MATCH (n:TesteFerramentas) DETACH DELETE n")


def um_fato(call: FakeCall) -> dict[str, object]:
    """A prosa é o último fato, como o modelo o recebe: com os marcadores no lugar dos valores."""
    fatos = [x for x in str(call.variables["fatos"]).splitlines() if x.startswith("[F")]
    escolhido = fatos[0] if call.variables.get("pergunta") in PROSA_PELO_TOTAL else fatos[-1]
    numero, texto = escolhido.removeprefix("[F").split("] ", 1)
    return {"afirmacoes": [{"texto": texto, "fatos": [int(numero)]}], "abstencao": None}


def modelo() -> FakeLLMGateway:
    vereditos = {"vereditos": [{"indice": 0, "veredito": "sustentada"}]}
    return FakeLLMGateway({"agente.explicacao": um_fato, "agente.juiz": vereditos})


@pytest.fixture
def ajustes(
    integration_settings: Settings, neo4j_exclusivo: Neo4jConn, redis_exclusivo: str
) -> Settings:
    """O commit do build entra na chave: com um por teste, nenhum acha a prosa de outro. Os prazos têm
    folga, porque num Neo4j recém-criado a primeira consulta demora."""
    return integration_settings.model_copy(update={
        "neo4j_uri": neo4j_exclusivo.uri, "neo4j_username": neo4j_exclusivo.username,
        "neo4j_password": SecretStr(neo4j_exclusivo.password),
        "redis_url": SecretStr(redis_exclusivo), "git_commit": uuid.uuid4().hex,
        "agent_query_timeout_s": 20.0, "agent_deadline_s": 40.0, "chat_timeout_s": 45.0,
    })  # fmt: skip


class Conversa:
    """Cada pergunta encontra um agente novo, como outro processo da API: só o grafo, o Redis e o
    modelo ficam."""

    def __init__(self, leitor: Leitor, redis: Redis, ajustes: Settings) -> None:
        self.leitor, self.redis, self.ajustes = leitor, redis, ajustes
        self.llm = modelo()

    async def perguntar(self, pergunta: str, *, com_cache: bool = True) -> AnswerResult:
        cache = CacheExplicacao(self.redis, ttl_s=60) if com_cache else None
        agente = AgenteRespostas(self.leitor, self.ajustes, cache=cache, gateway=self.llm)
        pedido = AnswerRequest(question=pergunta, request_id="it", deadline=time.monotonic() + 40)
        *_, done = [e async for e in agente.answer(pedido)]
        assert isinstance(done, DoneEvent)
        await agente.aguardar_segundo_plano()
        return done.result


@pytest.fixture
async def conversa(
    grafo: Driver, neo4j_exclusivo: Neo4jConn, ajustes: Settings
) -> AsyncIterator[Conversa]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    redis = Redis.from_url(ajustes.redis_url.get_secret_value())
    async with AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as driver:
        yield Conversa(Leitor(driver), redis, ajustes)
    await redis.aclose()


def essencia(r: AnswerResult) -> dict[str, Any]:
    """A resposta, sem o que é desta requisição."""
    return r.model_dump(
        exclude={"cache": True, "usage": True, "usage_calls": True, "latency_ms": True,
                 "queries": {"__all__": {"latency_ms"}}}
    )  # fmt: skip


@pytest.mark.parametrize("ferramenta", TABELA)
async def test_a_escrita_sai_na_resposta_seguinte_sem_avisar_o_cache(
    conversa: Conversa, grafo: Driver, ferramenta: str
) -> None:
    linha = TABELA[ferramenta]
    respostas = []
    for mudou in (False, True, False, True):
        grafo.execute_query(linha.escrita, mudou=mudou)
        r = await conversa.perguntar(linha.pergunta)
        assert (r.queries[0].ferramenta, r.claims[0].origem) == (ferramenta, "llm")
        assert essencia(r) == essencia(await conversa.perguntar(linha.pergunta, com_cache=False))
        respostas.append(r)

    antes, depois, volta, de_novo = map(essencia, respostas)
    assert antes == volta != depois == de_novo
    assert [r.cache.hit for r in respostas] == [False, False, True, True]


@pytest.mark.parametrize("ferramenta", [f for f, linha in TABELA.items() if linha.elemento])
async def test_a_decisao_do_escritorio_vale_na_resposta_seguinte(
    conversa: Conversa, grafo: Driver, ferramenta: str
) -> None:
    """Aprovado, rejeitado e aprovado; depois proposto, aprovado e proposto. Nunca há carga nova."""
    linha, anterior = TABELA[ferramenta], None
    for status in ("aprovado", "rejeitado", "aprovado", "proposto", "aprovado", "proposto"):
        grafo.execute_query(f"{linha.elemento} SET x.status = $status", status=status)
        agora = essencia(await conversa.perguntar(linha.pergunta))

        assert agora == essencia(await conversa.perguntar(linha.pergunta, com_cache=False)), status
        assert agora != anterior, status
        anterior = agora


ROTEIRO = [
    "Quais tipos de ativo existem e quais contribuintes os usam?",
    "Quais são os 5 contribuintes mais complexos?",
    "Quem tem o maior volume patrimonial?",
    "Quem tem mais operações entre familiares?",
    "Quais documentos são exigidos para participação societária?",
    "Quais documentos são exigidos para imóvel?",
    "O que falta no dossiê CT-001?",
    "Quais verificações existem?",
    "Calcule o imposto devido do CT-001",
    "Quais os 2 menos complexos?",
]


async def test_o_roteiro_da_demo_repetido_reaproveita_toda_explicacao(conversa: Conversa) -> None:
    primeira = [await conversa.perguntar(p) for p in ROTEIRO]
    chamadas = len(conversa.llm.calls)

    segunda = [await conversa.perguntar(p) for p in ROTEIRO]

    assert [r.cache.hit for r in primeira] == [False] * 10
    assert [r.cache.hit for r in segunda] == [True] * 8 + [False] * 2  # as duas abstenções
    assert [r.abstained for r in segunda] == [False] * 8 + [True] * 2
    assert len(conversa.llm.calls) == chamadas == 16


async def test_a_comparacao_chama_a_ferramenta_por_dossie_sem_o_modelo(conversa: Conversa) -> None:
    """Uma chamada por dossiê, a ordem do código e nenhuma prosa do modelo (#353)."""
    r = await conversa.perguntar("O CT-101 tem mais bens que o CT-102?")

    assert not r.abstained
    assert [q.ferramenta for q in r.queries] == ["declaracao_entregue", "declaracao_entregue"]
    assert r.claims[0].origem == "codigo"
    assert r.claims[0].texto.endswith(
        "CT-102, R$ 5.000,00 em 1 bem ou direito; CT-101, R$ 1.000,00 em 1 bem ou direito."
    )
    assert conversa.llm.calls == []

    # Controle: o filtro escrito antes dos dois dossiês vale para os dois.
    comum = await conversa.perguntar("Compare os bens de código 01 do CT-101 e do CT-102")
    assert not comum.abstained
    assert comum.claims[0].texto.endswith(
        "CT-102, R$ 5.000,00 em 1 bem ou direito; CT-101, R$ 0,00 em 0 bens e direitos."
    )
    assert conversa.llm.calls == []
    # Controle: o total dos pagamentos é o valor pago, com a parcela não dedutível na linha (com
    # um dossiê só, o modelo pode resumir o total; a frase do código vem logo em seguida).
    pagos = await conversa.perguntar("Qual o total dos pagamentos do CT-101?")
    assert not pagos.abstained
    assert any("com total de R$ 300,00" in c.texto for c in pagos.claims)

    teto = await conversa.perguntar("Compare os bens do CT-101, CT-102, CT-103, CT-104 e CT-105")
    assert (teto.abstained, teto.abstention_reason) == (True, "sem_contexto")
    assert "no máximo 4 dossiês" in teto.answer


@pytest.mark.parametrize(
    ("pergunta", "motivo"),
    [
        ("Quais rendimentos isentos do CT-101?", "só responde por quadro inteiro"),
        ("Quantos veículos o CT-101 declarou?", "só responde por quadro inteiro"),
        ("Qual o total de despesas médicas do CT-101?", "só responde por quadro inteiro"),
        ("Compare os bens de código 11 do CT-101 com os de código 01 do CT-102",
         "só responde por quadro inteiro"),
        ("Quais dívidas no exterior do CT-101?", "não dá para separar exterior e Brasil"),
        # Rodada 2: o valor pago não é o dedutível, e o filtro de um lado só não vale para os dois.
        ("Qual o total dedutível dos pagamentos do CT-101?", "não pelo dedutível"),
        ("Compare todos os bens do CT-102 com os bens de código 11 do CT-101",
         "os mesmos para todos os dossiês"),
        ("Compare todos os bens do CT-101 com os bens no exterior do CT-102",
         "os mesmos para todos os dossiês"),
        # #360, modo conservador: com "pagou", só o papel claro na mesma oração. O dossiê que paga
        # a renda, o verbo que atravessa outro CT, a vírgula no meio e as outras formas se abstêm.
        ("Quais rendimentos o CT-101 pagou em 2025?", "só responde por quadro inteiro"),
        ("Quais rendimentos a titular do CT-101 pagou em 2025?", "só responde por quadro inteiro"),
        ("Quais despesas do CT-101 o CT-102 pagou em 2025?", "só responde por quadro inteiro"),
        ("Quais despesas do CT-101 o CT102 pagou em 2025?", "só responde por quadro inteiro"),
        ("Quem pagou, em 2025, rendimentos ao CT-101?", "só responde por quadro inteiro"),
        ("Quais rendimentos foram pagos pelo CT-101 em 2025?", "só responde por quadro inteiro"),
        ("Quais despesas foram pagas ao titular do CT-101 em 2025?", "só responde por quadro inteiro"),
        ("Quais rendimentos foram pagos pelo CT-101 ao CT-102 em 2025?",
         "só responde por quadro inteiro"),
    ],
)  # fmt: skip
async def test_o_recorte_que_a_declaracao_nao_cobre_se_abstem(
    conversa: Conversa, pergunta: str, motivo: str
) -> None:
    """Nunca o quadro inteiro no lugar do recorte, nem país ausente como Brasil (revisão do #355)."""
    r = await conversa.perguntar(pergunta)

    assert r.abstained
    assert motivo in r.answer
    assert conversa.llm.calls == []
    if "quadro inteiro" in motivo:  # o roteador recusa antes de qualquer consulta
        assert r.queries == []


@pytest.mark.parametrize(
    ("pergunta", "total"),
    [
        ("Quais rendimentos o CT-101 recebeu em 2025?", "com total de R$ 1.200,00"),
        ("Quem pagou rendimentos ao CT-101 em 2025?", "com total de R$ 1.200,00"),
        ("Quem pagou rendimentos à titular do CT-101 em 2025?", "com total de R$ 1.200,00"),
        ("Quais despesas a titular do CT-101 pagou em 2025?", "com total de R$ 300,00"),
        ("Quais despesas o titular do CT-101 pagou em 2025?", "com total de R$ 300,00"),
        ("Quais despesas o CT-101 pagou em 2025?", "com total de R$ 300,00"),
    ],
)  # fmt: skip
async def test_o_ano_de_receber_ou_pagar_responde_com_o_quadro_do_dossie(
    conversa: Conversa, pergunta: str, total: str
) -> None:
    """Com o ano lido (#360), o papel claro do dossiê na mesma oração responde."""
    r = await conversa.perguntar(pergunta)

    assert not r.abstained, r.answer
    assert [q.ferramenta for q in r.queries] == ["declaracao_entregue"]
    assert any(total in c.texto for c in r.claims)


DOCUMENTO = uuid.uuid4().hex
RECEBIDO: LiteralString = """
MATCH (d:Dossie:TesteFerramentas {id: 'CT-001'}), (i:TesteFerramentas {id: 'IT-2'})
CREATE (doc:Documento:Contribuinte:TesteFerramentas {id: $id, hash: $id + $id,
  recebido_via: 'ingestao', ano_calendario: 2026, tipo_codigo: 'TD-ATO-SOCIETARIO', secoes: [11],
  classificacao_status: 'proposto'})
CREATE (doc)-[:INTEGRA]->(d), (doc)-[:REFERE_SE_A]->(i)
"""


def test_a_correcao_do_consultor_muda_a_completude_do_dossie_e_so_dele(
    grafo: Driver, ajustes: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pelas rotas de verdade, com o agente que a app monta. Só a sessão e o modelo são falsos."""
    grafo.execute_query(RECEBIDO, id=DOCUMENTO)
    llm = modelo()
    monkeypatch.setattr(api, "_gateway_do_agente", lambda *_: llm)
    app = api.create_app(
        ajustes, chat_memory=NoMemory(), chat_audit=NoAudit(), chat_conversas=NoConversas()
    )
    with TestClient(liberar_sessao(app)) as client:

        def falta(dossie: str) -> tuple[str, int]:
            """A resposta e quantas chamadas ao modelo ela custou."""
            antes = len(llm.calls)
            corpo = client.post("/v1/chat", json={"question": f"O que falta no dossiê {dossie}?"})
            assert client.portal is not None
            client.portal.call(app.state.answer_agent.aguardar_segundo_plano)
            done = json.loads(corpo.text.strip().splitlines()[-1].removeprefix("data: "))
            return done["result"]["answer"], len(llm.calls) - antes

        def corrigir(tipo: str) -> None:
            r = client.post(
                f"/v1/documents/{DOCUMENTO}/classificacao/correcao",
                json={"tipo_codigo": tipo, "secoes": [11]},
            )
            assert r.status_code == 200, r.text

        (errado, _), (outro, _) = falta("CT-001"), falta("CT-002")
        assert "Quotas Beta Ltda." in errado

        corrigir("TD-BALANCO-PARTICIPACAO")
        certo, custo = falta("CT-001")
        assert ("Quotas Beta Ltda." not in certo, custo) == (True, 2)
        assert falta("CT-002") == (outro, 0)  # a escrita num dossiê não toca a do outro

        corrigir("TD-ATO-SOCIETARIO")
        assert falta("CT-001") == (errado, 0)
        corrigir("TD-BALANCO-PARTICIPACAO")
        assert falta("CT-001") == (certo, 0)


@pytest.mark.parametrize(
    ("pergunta", "dossies", "frase"),
    [
        ("Quais os 3 mais complexos por volume patrimonial?", {"CT-001", "CT-002", "CT-003"},
         "Considerei só os dossiês reais: os sintéticos (SINT), de demonstração, ficaram de fora"),
        ("Quais os 3 mais complexos por volume patrimonial entre os sintéticos?", set(SINTETICOS),
         "Considerei só os dossiês sintéticos (SINT), de demonstração, como a pergunta pede."),
    ],
)  # fmt: skip
async def test_o_agregado_diz_quais_dossies_considerou(
    conversa: Conversa, grafo: Driver, pergunta: str, dossies: set[str], frase: str
) -> None:
    """#364: por padrão, só os reais; os sintéticos, quando a pergunta os pede."""
    grafo.execute_query(CRIAR_SINTETICOS)

    r = await conversa.perguntar(pergunta)

    assert not r.abstained, r.answer
    assert {linha[1] for linha in r.tables[0].linhas} == dossies
    assert r.claims[-1].texto.startswith(frase)  # no fim, como a frase do ano
    assert frase in r.answer
    assert any(c.origem == "llm" for c in r.claims)  # e o resumo do modelo continua


REAIS_DA_FIXTURE = {"CT-001", "CT-002", "CT-003"}
SO_REAIS = "Considerei só os dossiês reais: os sintéticos (SINT), de demonstração, ficaram de fora"
SO_SINT = "Considerei só os dossiês sintéticos (SINT), de demonstração, como a pergunta pede."
TODOS = "Considerei os dossiês reais e os sintéticos (SINT), de demonstração, como a pergunta pede."


@pytest.mark.parametrize(
    ("pergunta", "coluna", "dossies", "frase"),
    [
        # Revisão do Coruja no #365: a negação dá a mesma tabela do padrão.
        ("Quais os 3 mais complexos por volume patrimonial sem incluir os sintéticos?", 1,
         REAIS_DA_FIXTURE, SO_REAIS),
        ("Quais os 3 mais complexos por volume patrimonial? Não inclua os sintéticos.", 1,
         REAIS_DA_FIXTURE, SO_REAIS),
        ("Quais os 3 mais complexos por volume patrimonial, incluindo os sintéticos?", 1,
         set(SINTETICOS), TODOS),  # o imóvel grande de cada sintético passa à frente
        ("Qual o ranking de reais e sintéticos por volume patrimonial?", 1,
         set(SINTETICOS) | {"CT-001", "CT-002"}, TODOS),  # top 5: o CT-003 tem volume zero
        ("Quantos dossiês SINT existem?", 0, set(SINTETICOS), SO_SINT),
        ("Liste os dossiês incluindo os SINT", 0, set(SINTETICOS) | REAIS_DA_FIXTURE, TODOS),
        ("Liste os dossiês sem os sintéticos", 0, REAIS_DA_FIXTURE, SO_REAIS),
        # Rodada 2 do Coruja.
        ("Liste os dossiês, não inclua os reais", 0, set(SINTETICOS), SO_SINT),
        ("Ranking exclusivamente dos dossiês sintéticos por volume patrimonial", 1,
         set(SINTETICOS), SO_SINT),
        ("Quais os 3 mais complexos por volume patrimonial excluindo os sintéticos?", 1,
         REAIS_DA_FIXTURE, SO_REAIS),
    ],
)  # fmt: skip
async def test_a_amostra_pedida_de_varios_jeitos(
    conversa: Conversa, grafo: Driver, pergunta: str, coluna: int, dossies: set[str], frase: str
) -> None:
    grafo.execute_query(CRIAR_SINTETICOS)

    r = await conversa.perguntar(pergunta)

    assert not r.abstained, r.answer
    assert {linha[coluna] for linha in r.tables[0].linhas} == dossies
    assert r.claims[-1].texto.startswith(frase)
