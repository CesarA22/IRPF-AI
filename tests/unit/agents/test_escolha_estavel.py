"""A mesma pergunta sobre os mesmos textos tem a mesma escolha (#284). O gateway é o de verdade, com o
cache em memória; o provedor é falso e muda de ideia a cada leitura, como o modelo faz."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

import httpx2
import pytest
from openai import AsyncOpenAI

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.vetorial import ResultadoBusca, buscar
from irpf_ai.core.config import Settings
from irpf_ai.llm import InMemoryLLMCache, LLMCache, OpenAIGateway, track_usage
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
        self.prender: str | None = None  # a próxima leitura deste tipo só responde quando soltarem
        self.presa, self.solta = asyncio.Event(), asyncio.Event()

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/embeddings"):
            return embeddings_response(request)
        tipo = json.loads(request.content)["text"]["format"]["name"]
        self.leituras.append(tipo)
        fila = self.filas[tipo]
        resposta = response_ok(fila.pop(0) if len(fila) > 1 else fila[0])
        if tipo == self.prender:
            self.prender = None
            self.presa.set()
            await self.solta.wait()
        return resposta


class Rota:
    """A rota com o gateway de verdade. `nos` é o grafo de agora."""

    def __init__(
        self, settings: Settings, provedor: Indeciso, cache: LLMCache | None = None
    ) -> None:
        self.provedor, self.cache = provedor, cache or InMemoryLLMCache()
        self.cache_ttl_s = settings.rota_vetorial_cache_ttl_s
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
                pseudonimizar=lambda t: t, restante_s=lambda: 8.0, cache_ttl_s=self.cache_ttl_s,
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
    ],
    ids=["outro texto", "o juiz recusaria"],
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
    ("escolhas", "juizos", "leituras"),
    [
        ([selecao("A")], [NAO, SIM], [*LEITURA, "Pareceres"]),
        ([selecao(situacao="mesmo_assunto"), selecao("A")], [SIM], ["Selecao", *LEITURA]),
        ([selecao("F"), selecao("A")], [SIM], ["Selecao", *LEITURA]),  # letra sem texto
    ],
    ids=["o juiz recusou", "a seleção não achou", "a seleção apontou o nada"],
)
async def test_a_leitura_que_termina_em_abstencao_nao_fica_guardada(
    montar: Montar, escolhas: list[Resposta], juizos: list[Resposta], leituras: list[str]
) -> None:
    """#335: a leitura azarada ficava valendo por 7 dias para toda repetição da pergunta. Agora a
    seguinte lê de novo, e a que leva a uma citação fica guardada como antes (#284)."""
    rota = montar(escolhas, juizos)

    respostas = [await rota.perguntar() for _ in range(3)]

    assert [citacoes(r) for r in respostas] == [[], ["Um."], ["Um."]]
    assert respostas[0].resultado.vazio_motivo is not None
    assert rota.provedor.leituras == leituras


async def test_a_leitura_dos_propostos_fica_guardada_mesmo_sem_citacao(montar: Montar) -> None:
    """O proposto nunca decide entre resposta e abstenção: o que sai ao lado da resposta aprovada não
    pode variar entre repetições (#284, #335)."""
    rota = montar([selecao("A"), selecao(situacao="mesmo_assunto"), selecao("A")], [SIM])
    rota.nos = [no(1, "Um."), no(2, "Dois.", elos=["proposto"])]

    respostas = [await rota.perguntar() for _ in range(3)]

    assert [citacoes(r) for r in respostas] == [["Um."]] * 3
    assert rota.provedor.leituras.count("Selecao") == 2  # uma por grupo, e só na primeira


@pytest.mark.parametrize(
    ("escolhas", "juizos"),
    [([selecao(situacao="mesmo_assunto"), selecao("A")], [SIM]),
     ([selecao("A")], [NAO, SIM])],
    ids=["a seleção recusou", "o juiz recusou"],
)  # fmt: skip
async def test_a_recusa_do_proposto_nao_vale_quando_ele_vira_aprovado(
    montar: Montar, escolhas: list[Resposta], juizos: list[Resposta]
) -> None:
    """A mesma pergunta e o mesmo texto: a leitura dos propostos fica guardada sempre, e a dos
    aprovados só quando cita. Com a mesma chave, o texto promovido herdava a recusa (#335)."""
    rota = montar(escolhas, juizos)
    proposto, aprovado = [no(1, "Um.", elos=["proposto"])], [no(1, "Um.")]
    respostas = []
    for nos in (proposto, aprovado, aprovado, proposto):
        rota.nos = nos
        respostas.append(await rota.perguntar())

    assert [citacoes(r) for r in respostas[1:3]] == [["Um."], ["Um."]]
    # A volta a proposto traz a leitura de antes, guardada, sem ler de novo.
    assert citacoes(respostas[3]) == citacoes(respostas[0])
    assert rota.provedor.leituras.count("Selecao") == 2  # uma como proposto, uma como aprovado


@pytest.mark.parametrize(
    ("etapa", "escolhas", "juizos", "sai"),
    [
        ("Selecao", [selecao("A"), selecao("B")], [SIM], [["Dois."]] * 4),
        ("Pareceres", [selecao("A")], [NAO, SIM], [["Um."]] * 4),
        # A atrasada aceitou, mas as duas de antes recusaram: a recusa não ficou guardada.
        ("Pareceres", [selecao("A")], [SIM, NAO], [[], [], ["Um."], ["Um."]]),
    ],
    ids=["seleção", "o juiz aceita primeiro", "o juiz recusa primeiro"],
)
async def test_duas_perguntas_iguais_ao_mesmo_tempo_tem_a_mesma_escolha(
    montar: Montar, etapa: str, escolhas: list[Resposta], juizos: list[Resposta],
    sai: list[list[str]],
) -> None:  # fmt: skip
    """As duas acham o cache vazio, e as duas leem. Vale a leitura guardada primeiro: a atrasada
    responde com ela, e não a troca. A que termina em abstenção não é guardada (#335)."""
    rota = montar(escolhas, juizos)
    rota.provedor.prender = etapa
    async with asyncio.timeout(5):
        atrasada = asyncio.create_task(rota.perguntar())
        await rota.provedor.presa.wait()
        antes = [citacoes(await rota.perguntar()) for _ in range(2)]
        rota.provedor.solta.set()
        depois = [citacoes(await atrasada), citacoes(await rota.perguntar())]

    assert antes + depois == sai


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
    # Uma leitura como proposto e outra como aprovado (#335); a volta a proposto vem do cache.
    assert rota.provedor.leituras == LEITURA * 2


async def test_o_cache_guarda_so_letras_e_hashes(montar: Montar) -> None:
    """O manual interno é confidencial. O que o modelo escreve sobre ele também, e a pergunta."""
    rota = montar([selecao("A")], [SIM])
    rota.nos = [no(1, "Regra do escritório.", tipo="manual_interno")]

    r = await rota.perguntar()

    assert citacoes(r) == ["Regra do escritório."]
    guardadas = [json.loads(v) for v in rota.cache.data.values() if v.startswith(b"{")]
    assert guardadas == [
        {"situacao": "responde", "textos": ["A"]},
        {"pareceres": [{"citacao": "A", "caso_da_regra": "", "responde": True}]},
    ]
    # E o vetor da pergunta. Os nomes são só hash: o da pergunta, o do texto lido e o da entrada.
    nomes = [re.sub("[0-9a-f]{16,}", "#", chave) for chave in rota.cache.data]
    # A pergunta, o texto e a leitura (dos aprovados ou dos propostos, #335): só hashes.
    assert nomes == ["irpf:llm:v1:#", *["irpf:llm:v1:escolha:#.#.#:#"] * 2]
