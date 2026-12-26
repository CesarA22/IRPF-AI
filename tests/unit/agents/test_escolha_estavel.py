"""A mesma pergunta sobre os mesmos textos tem a mesma escolha (#284). O gateway é o de verdade, com o
cache em memória; o provedor é falso e muda de ideia a cada leitura, como o modelo faz."""

import json
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

import httpx2
import pytest
from openai import AsyncOpenAI

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.vetorial import ResultadoBusca, buscar
from irpf_ai.core.config import Settings
from irpf_ai.llm import InMemoryLLMCache, OpenAIGateway, track_usage
from irpf_ai.llm.usage import UsageTracker
from tests.unit.agents.test_contexto import LeitorFalso
from tests.unit.agents.test_vetorial import PERGUNTA, citacoes, no, pareceres, selecao
from tests.unit.llm.conftest import embeddings_response, response_ok

type Resposta = dict[str, Any]
LEITURA = ["Selecao", "Pareceres"]


class Indeciso:
    """O provedor: cada leitura do mesmo tipo dá a resposta seguinte da fila, e a última se repete."""

    def __init__(self, escolhas: Sequence[Resposta], juizos: Sequence[Resposta]) -> None:
        self.filas = {"Selecao": list(escolhas), "Pareceres": list(juizos)}
        self.leituras: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/embeddings"):
            return embeddings_response(request)
        tipo = json.loads(request.content)["text"]["format"]["name"]
        self.leituras.append(tipo)
        fila = self.filas[tipo]
        return response_ok(fila.pop(0) if len(fila) > 1 else fila[0])


class Rota:
    """A rota com o gateway de verdade. `nos` é o grafo de agora."""

    def __init__(self, settings: Settings, provedor: Indeciso) -> None:
        self.provedor, self.cache = provedor, InMemoryLLMCache()
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(provedor))
        self.cliente = AsyncOpenAI(api_key="sk-teste", max_retries=0, http_client=http)
        modelos = {"openai_model_fast": "rapido", "openai_embedding_model": "vetor",
                   "openai_embedding_dimensions": 8}  # fmt: skip
        self.gateway = OpenAIGateway(
            settings.model_copy(update=modelos), client=self.cliente, cache=self.cache
        )
        self.nos = [no(1, "Um."), no(2, "Dois.")]
        self.uso = UsageTracker()  # o da última pergunta

    async def perguntar(self, pergunta: str = PERGUNTA) -> ResultadoBusca:
        with track_usage() as self.uso:
            return await buscar(
                self.gateway, Consultas(LeitorFalso(self.nos), timeout_s=1.0), pergunta=pergunta,
                pseudonimizar=lambda t: t, restante_s=lambda: 8.0,
            )  # fmt: skip

    async def fechar(self) -> None:
        await self.gateway.aclose()
        await self.cliente.close()


type Montar = Callable[[Sequence[Resposta], Sequence[Resposta]], Rota]


@pytest.fixture
async def montar(settings: Settings) -> AsyncIterator[Montar]:
    rotas: list[Rota] = []

    def nova(escolhas: Sequence[Resposta], juizos: Sequence[Resposta]) -> Rota:
        rotas.append(Rota(settings, Indeciso(escolhas, juizos)))
        return rotas[-1]

    yield nova
    for rota in rotas:
        await rota.fechar()


SIM, NAO = pareceres(("A", True)), pareceres(("A", False))


@pytest.mark.parametrize(
    ("escolhas", "juizos", "leituras", "saem"),
    [
        ([selecao("A"), selecao("B")], [SIM], LEITURA, ["Um."]),
        ([selecao("A")], [SIM, NAO], LEITURA, ["Um."]),
        # A recusa também se repete: perguntar de novo não é um jeito de conseguir uma resposta.
        ([selecao("A")], [NAO, SIM], LEITURA, []),
        ([selecao(situacao="mesmo_assunto"), selecao("A")], [SIM], ["Selecao"], []),
    ],
    ids=["outro texto", "o juiz recusaria", "o juiz aceitaria", "agora responderia"],
)
async def test_a_mesma_pergunta_sobre_os_mesmos_textos_tem_a_mesma_escolha(
    montar: Montar, escolhas: list[Resposta], juizos: list[Resposta], leituras: list[str],
    saem: list[str],
) -> None:  # fmt: skip
    rota = montar(escolhas, juizos)

    respostas = [await rota.perguntar() for _ in range(3)]

    assert [citacoes(r) for r in respostas] == [saem] * 3
    assert len({repr(r.passos) + str(r.resultado.vazio_motivo) for r in respostas}) == 1
    assert rota.provedor.leituras == leituras
    # A auditoria vê as leituras reaproveitadas, com o prompt delas e sem custo.
    assert [(u.cached, u.cost_usd) for u in rota.uso.calls] == [(True, 0.0)] * (len(leituras) + 1)
    assert [u.prompt_id for u in rota.uso.calls][1:] == ["agente.selecao", "agente.pertinencia"][
        : len(leituras)
    ]


@pytest.mark.parametrize(
    "nos",
    [
        [no(1, "Um, só para o espólio."), no(2, "Dois.")],
        [no(1, "Um.", hierarquia=["Espólio"]), no(2, "Dois.")],
        [no(1, "Um.", versao="IRPF 2027"), no(2, "Dois.")],
        [no(2, "Dois."), no(1, "Um.")],
        [no(1, "Um.")],
        [no(1, "Um."), no(2, "Dois."), no(3, "Três.")],
        [no(1, "Um."), no(2, "Dois.", elos=["proposto"])],
    ],
    ids=["texto", "título", "edição", "ordem", "sai um", "entra um", "um vira proposto"],
)
async def test_o_que_muda_no_grafo_e_lido_de_novo_e_a_volta_traz_a_escolha_de_antes(
    montar: Montar, nos: list[dict[str, Any]]
) -> None:
    rota = montar([selecao("A"), selecao(situacao="mesmo_assunto")], [SIM])
    antes = rota.nos
    assert citacoes(await rota.perguntar()) == ["Um."]

    rota.nos = nos
    assert citacoes(await rota.perguntar()) == []
    assert rota.provedor.leituras[2:] == ["Selecao"] * (1 + ("proposto" in str(nos)))

    rota.nos = antes
    assert citacoes(await rota.perguntar()) == ["Um."]


async def test_outra_pergunta_tem_a_propria_leitura(montar: Montar) -> None:
    """Pelo texto exato: "-100" e "+100" são casos diferentes."""
    rota = montar([selecao("A"), selecao("B")], [SIM])

    saidas = [citacoes(await rota.perguntar(f"E um saldo de {x}100?")) for x in ("-", "+", "-")]

    assert saidas == [["Um."], ["Dois."], ["Um."]]


async def test_o_status_e_o_do_grafo_de_agora_e_nao_o_da_escolha_guardada(montar: Montar) -> None:
    rota = montar([selecao("A")], [SIM])
    sinais = []
    for elos in (["proposto"], ["aprovado"], ["proposto"], ["rejeitado"]):
        # A consulta da busca não devolve o rejeitado.
        rota.nos = [no(1, "Um.", elos=elos)] if elos != ["rejeitado"] else []
        sinais.append([f.sinalizacoes for f in (await rota.perguntar()).resultado.fatos])

    assert sinais == [[["proposto"]], [[]], [["proposto"]], []]
    assert rota.provedor.leituras == LEITURA


async def test_o_cache_guarda_so_letras(montar: Montar) -> None:
    """O manual interno é confidencial. O que o modelo escreve sobre ele também."""
    rota = montar([selecao("A")], [SIM])
    rota.nos = [no(1, "Regra do escritório.", tipo="manual_interno")]

    r = await rota.perguntar()

    assert citacoes(r) == ["Regra do escritório."]
    guardadas = [json.loads(v) for v in rota.cache.data.values() if v.startswith(b"{")]
    assert guardadas == [
        {"situacao": "responde", "textos": ["A"]},
        {"pareceres": [{"citacao": "A", "caso_da_regra": "", "responde": True}]},
    ]
    assert len(rota.cache.data) == len(guardadas) + 1  # e o vetor da pergunta
