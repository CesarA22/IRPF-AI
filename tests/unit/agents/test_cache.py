"""Cache da explicação (#277): a ferramenta consulta o grafo a cada pergunta, e só a prosa é
reaproveitada, enquanto a pergunta e os fatos forem os mesmos."""

import asyncio
import time
from collections.abc import Callable, Mapping
from typing import Any
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import RedisError

from irpf_ai.agents.answer import agent
from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import LEITURA_S, CacheExplicacao, ExplicacaoGuardada, chave
from irpf_ai.agents.contract import AnswerRequest, AnswerResult, DoneEvent, StatusEvent
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeCall, LLMQuotaError
from tests.unit.agents.test_agente import (
    CPF_SINTETICO,
    PERGUNTA,
    FerramentaFalsa,
    GrafoFalso,
    RedisFalso,
    requisicao,
    resultado,
    rodar,
)
from tests.unit.agents.test_explicacao import FATO_IMOVEL, _fake

IMOVEL = "TipoItem:TI-IMOVEL"
TOTAL = FerramentaFalsa().total


class Cenario:
    """Um grafo, um Redis e um LLM. Cada pergunta encontra um agente novo, como outro processo."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.grafo, self.ferramenta, self.redis = GrafoFalso(), FerramentaFalsa(), RedisFalso()
        self.llm = _fake("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2])

    def agente(
        self,
        *,
        com_cache: bool = True,
        relogio: Callable[[], float] = time.monotonic,
        **ajustes: Any,
    ) -> AgenteRespostas:
        return AgenteRespostas(
            self.grafo,
            self.settings.model_copy(update=ajustes),
            ferramentas={self.ferramenta.nome: self.ferramenta},
            gateway=self.llm,
            cache=CacheExplicacao(self.redis, ttl_s=60) if com_cache else None,
            relogio=relogio,
        )

    async def perguntar(
        self, pergunta: str = PERGUNTA, *, rid: str = "r1", **agente: Any
    ) -> AnswerResult:
        ag = self.agente(**agente)
        r = resultado(await rodar(ag, requisicao(pergunta, rid=rid)))
        await ag.aguardar_segundo_plano()
        return r


def essencia(r: AnswerResult) -> dict[str, Any]:
    """A resposta, sem o que é desta requisição."""
    return r.model_dump(exclude={"cache", "usage", "usage_calls", "latency_ms"})


async def test_a_ferramenta_roda_sempre_e_so_a_prosa_e_reaproveitada(settings: Settings) -> None:
    c = Cenario(settings)

    primeira = await c.perguntar(rid="r1")
    segunda = await c.perguntar(
        "  quais TIPOS de ativo existem e quais contribuintes os usam  ", rid="r2"
    )

    assert c.ferramenta.chamadas == 2
    assert len(c.llm.calls) == 2  # a geração e o juiz da primeira
    assert (primeira.cache.hit, segunda.cache.hit) == (False, True)
    assert segunda.cache.origin_request_id == "r1"
    assert (segunda.usage.calls, segunda.usage_calls) == (0, [])
    assert [x.origem for x in segunda.claims] == ["llm", "codigo", "codigo"]
    assert essencia(segunda) == essencia(primeira)
    assert list(c.redis.ttls.values()) == [60]


# O que o escritório ou a API mudam no grafo, sem carga nova. O segundo argumento: mudou ou voltou.
MUDANCAS: dict[str, Callable[[Cenario, bool], None]] = {
    "valor de um fato": lambda c, sim: setattr(
        c.ferramenta, "fato", FATO_IMOVEL.replace("1 item", "2 itens") if sim else FATO_IMOVEL
    ),
    "o primeiro fato": lambda c, sim: setattr(
        c.ferramenta, "total", "A ontologia tem 2 tipos de ativo." if sim else TOTAL
    ),
    "outro nó citado, com o mesmo texto": lambda c, sim: setattr(
        c.ferramenta, "citado", "TipoItem:TI-IMOVEL-RURAL" if sim else IMOVEL
    ),
    "célula da tabela": lambda c, sim: setattr(
        c.ferramenta, "celula", "CT-001 e CT-002" if sim else "CT-001"
    ),
    "relação proposta": lambda c, sim: setattr(c.ferramenta, "sinal_proposto", sim),
    "nó citado proposto": lambda c, sim: setattr(
        c.grafo, "status", {IMOVEL: "proposto"} if sim else {}
    ),
    "nó citado rejeitado": lambda c, sim: setattr(
        c.grafo, "status", {IMOVEL: "rejeitado"} if sim else {}
    ),
    "nó citado apagado": lambda c, sim: setattr(c.grafo, "inexistentes", {IMOVEL} if sim else {}),
    "propriedade do nó citado": lambda c, sim: setattr(
        c.grafo, "props_extra", {IMOVEL: {"nome": "Imóvel rural"}} if sim else {}
    ),
    "nada mais a responder": lambda c, sim: setattr(c.ferramenta, "vazia", sim),
}


@pytest.mark.parametrize("mudanca", MUDANCAS)
async def test_o_que_muda_no_grafo_sai_na_resposta_seguinte(
    settings: Settings, mudanca: str
) -> None:
    """Ida e volta, duas vezes: vale sempre o grafo de agora, e nunca o da resposta guardada."""
    c = Cenario(settings)
    antes = essencia(await c.perguntar())

    for mudou in (True, False, True, False):
        MUDANCAS[mudanca](c, mudou)
        agora = essencia(await c.perguntar())

        assert agora == essencia(await c.perguntar(com_cache=False)), mudou
        assert (agora != antes) is mudou


@pytest.mark.parametrize(
    ("mudanca", "reaproveita"),
    [
        ("valor de um fato", False),
        ("o primeiro fato", False),  # a prosa não o cita, mas o modelo o leu
        ("outro nó citado, com o mesmo texto", False),
        ("relação proposta", False),
        ("nó citado proposto", False),
        ("célula da tabela", True),  # o modelo não lê a tabela, que sai sempre a de agora
        ("propriedade do nó citado", True),
    ],
)
async def test_a_prosa_so_e_reaproveitada_com_todos_os_fatos_iguais(
    settings: Settings, mudanca: str, reaproveita: bool
) -> None:
    c = Cenario(settings)
    await c.perguntar()

    MUDANCAS[mudanca](c, True)
    assert (await c.perguntar()).cache.hit is reaproveita

    MUDANCAS[mudanca](c, False)
    assert (await c.perguntar()).cache.hit


async def test_o_que_muda_enquanto_o_modelo_escreve_sai_na_resposta_seguinte(
    settings: Settings,
) -> None:
    """A resposta em voo sai com os fatos que leu, e a prosa dela não serve aos novos."""
    c = Cenario(settings)
    prosa = c.llm.responses["agente.explicacao"]

    def muda_e_escreve(_: FakeCall) -> Any:
        c.ferramenta.fato = FATO_IMOVEL.replace("1 item", "2 itens")
        return prosa

    c.llm.responses["agente.explicacao"] = muda_e_escreve

    em_voo, seguinte, terceira = [await c.perguntar() for _ in range(3)]

    assert [r.cache.hit for r in (em_voo, seguinte, terceira)] == [False, False, True]
    assert ["2 itens" in r.answer for r in (em_voo, seguinte, terceira)] == [False, True, True]


async def test_outra_pergunta_com_os_mesmos_fatos_tem_a_propria_prosa(settings: Settings) -> None:
    c = Cenario(settings)
    await c.perguntar()

    r = await c.perguntar("Quais tipos de ativo existem?")

    assert (r.cache.hit, len(c.llm.calls), len(c.redis.dados)) == (False, 4, 2)


@pytest.mark.parametrize(
    ("uma", "outra", "mesma"),
    [
        ("Quais tipos existem?", "  quais  TIPOS existem", True),
        ("O saldo é de -100?", "O saldo é de +100?", False),
        ("Com valor > 100?", "Com valor < 100?", False),
        ("Falta a nota, e o recibo?", "Falta a nota e o recibo?", False),
    ],
)
def test_na_chave_so_caixa_espaco_e_pontuacao_no_fim_nao_mudam_a_pergunta(
    uma: str, outra: str, mesma: bool
) -> None:
    chaves = {
        chave(p, [], modelo="m", limiar=0.7, agent_version="v", prompt_versions={}, build="b")
        for p in (uma, outra)
    }
    assert (len(chaves) == 1) is mesma


@pytest.mark.parametrize(
    "ajuste",
    [
        {"openai_model_fast": "outro-modelo"},
        {"agent_confidence_threshold": 0.8},
        {"git_commit": "outro-build"},
    ],
)
async def test_o_ajuste_que_produz_a_prosa_esta_na_chave(
    settings: Settings, ajuste: Mapping[str, Any]
) -> None:
    c = Cenario(settings)
    await c.perguntar()

    r = await c.perguntar(**ajuste)

    assert (r.cache.hit, len(c.llm.calls)) == (False, 4)


@pytest.mark.parametrize(
    ("nome", "valor"),
    [("AGENT_VERSION", "respostas-x"), ("PROMPT_VERSIONS", {"agente.explicacao": "0"})],
)
async def test_a_versao_do_agente_e_dos_prompts_esta_na_chave(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, nome: str, valor: object
) -> None:
    c = Cenario(settings)
    await c.perguntar()
    monkeypatch.setattr(agent, nome, valor)

    assert not (await c.perguntar()).cache.hit


@pytest.mark.parametrize(
    "mudanca",
    ["nada mais a responder", "nó citado rejeitado", "cpf na tabela", "cpf no nó citado"],
)
async def test_abstencao_nao_guarda_nada(settings: Settings, mudanca: str) -> None:
    c = Cenario(settings)
    if mudanca == "cpf na tabela":
        c.ferramenta.celula = f"titular {CPF_SINTETICO}"
    elif mudanca == "cpf no nó citado":
        c.grafo.props_extra = {IMOVEL: {"nome": f"imóvel de {CPF_SINTETICO}"}}
    else:
        MUDANCAS[mudanca](c, True)

    assert (await c.perguntar()).abstained

    assert (c.redis.dados, c.llm.calls) == ({}, [])


async def test_fechar_o_gerador_no_done_ainda_guarda(settings: Settings) -> None:
    c = Cenario(settings)
    ag = c.agente()

    gerador = ag.answer(requisicao())
    async for evento in gerador:
        if isinstance(evento, DoneEvent):
            break  # como o ChatService do #43: para no terminal e fecha o gerador
    await gerador.aclose()
    await ag.aguardar_segundo_plano()

    assert (await c.perguntar()).cache.hit


class RedisRuim(RedisFalso):
    def __init__(self, erro: Exception | None) -> None:
        super().__init__()
        self.erro = erro

    async def get(self, name: str) -> bytes | None:
        if self.erro is None:
            await asyncio.sleep(30)
            return None
        raise self.erro

    async def set(self, name: str, value: bytes, ex: int | None = None) -> None:
        if self.erro is not None:
            raise self.erro


@pytest.mark.parametrize("erro", [None, RedisError("fora do ar"), OSError("rede")])
async def test_redis_lento_ou_fora_do_ar_vale_como_cache_vazio(
    settings: Settings, erro: Exception | None
) -> None:
    """Os fatos já estão verificados: a resposta não espera pelo cache."""
    c = Cenario(settings)
    c.redis = RedisRuim(erro)
    inicio = time.monotonic()

    r = await c.perguntar()

    assert time.monotonic() - inicio < LEITURA_S + 1
    assert (r.cache.hit, r.claims[0].origem) == (False, "llm")


@pytest.mark.parametrize("erro", [RedisError("fora do ar"), OSError("rede")])
async def test_gravar_com_o_redis_fora_do_ar_nao_levanta(erro: Exception) -> None:
    """Roda em segundo plano: ninguém receberia o erro."""
    vazia = ExplicacaoGuardada(request_id="r1", claims=[], passos=[], componentes={})

    await CacheExplicacao(RedisRuim(erro), ttl_s=60).gravar("k", vazia)


async def test_a_leitura_do_cache_cabe_no_prazo_da_pergunta(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Com o relógio parado: numa máquina carregada, 50 ms de verdade acabavam antes da leitura."""
    ler = AsyncMock(return_value=None)
    monkeypatch.setattr(CacheExplicacao, "ler", ler)
    agente = Cenario(settings).agente(relogio=lambda: 1000.0)
    pedido = AnswerRequest(question=PERGUNTA, request_id="r1", deadline=1000.0 + LEITURA_S / 2)

    r = resultado(await rodar(agente, pedido))

    assert [c.kwargs["timeout_s"] for c in ler.await_args_list] == [pytest.approx(LEITURA_S / 2)]
    assert (r.abstained, [x.origem for x in r.claims]) == (False, ["codigo", "codigo"])


async def test_entrada_ilegivel_vale_como_cache_vazio(settings: Settings) -> None:
    c = Cenario(settings)
    await c.perguntar()
    [chave] = c.redis.dados
    c.redis.dados[chave] = b'{"request_id": "r0"}'  # o contrato mudou desde a gravação

    r = await c.perguntar()

    assert (r.cache.hit, r.claims[0].origem) == (False, "llm")


async def test_pedido_com_prazo_vencido_nao_e_atendido_pelo_cache(settings: Settings) -> None:
    c = Cenario(settings)
    await c.perguntar()

    r = resultado(await rodar(c.agente(), requisicao(prazo_s=-1)))

    assert (r.abstention_reason, r.cache.hit, c.ferramenta.chamadas) == ("prazo_esgotado", False, 1)


async def test_o_cache_nao_depende_da_versao_da_carga(settings: Settings) -> None:
    """A chave é o conteúdo. Carga nova com os mesmos fatos reaproveita a prosa."""
    c = Cenario(settings)
    c.grafo.versao = None
    await c.perguntar()
    c.grafo.versao = "carga-2"

    r = await c.perguntar()

    assert r.cache.hit
    assert (r.versao_carga or "").endswith("carga-2")


async def test_llm_desligado_nao_usa_a_prosa_guardada(settings: Settings) -> None:
    c = Cenario(settings)
    await c.perguntar()

    r = await c.perguntar(explicacao_llm="off")

    assert (r.cache.hit, [x.origem for x in r.claims]) == (False, ["codigo", "codigo"])


@pytest.mark.parametrize("guardada", [True, False])
async def test_com_o_disjuntor_aberto_nada_e_gerado(settings: Settings, guardada: bool) -> None:
    """A prosa guardada ainda serve. Sem ela saem os fatos, e a próxima pergunta tenta de novo."""
    c = Cenario(settings)
    if guardada:
        await c.perguntar()
    ag = c.agente()
    bilhete = ag._disjuntor.permitir()
    assert bilhete is not None
    ag._disjuntor.concluir(bilhete, chamou=True, erro=LLMQuotaError)
    assert ag._disjuntor.aberto()

    eventos = await rodar(ag, requisicao(rid="r2"))

    await ag.aguardar_segundo_plano()
    r = resultado(eventos)
    assert (r.cache.hit, r.claims[0].origem) == (guardada, "llm" if guardada else "codigo")
    assert (len(c.llm.calls), len(c.redis.dados)) == ((2, 1) if guardada else (0, 0))
    # A tela não diz que está escrevendo.
    assert "gerando" not in [e.stage for e in eventos if isinstance(e, StatusEvent)]


async def test_cache_desligado_gera_a_cada_pergunta(settings: Settings) -> None:
    c = Cenario(settings)

    for _ in range(2):
        r = await c.perguntar(agent_cache_enabled=False)

    assert (r.cache.hit, len(c.llm.calls), c.redis.dados) == (False, 4, {})
