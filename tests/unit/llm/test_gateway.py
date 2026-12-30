import asyncio
import re
import time
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError
from structlog.testing import capture_logs

from irpf_ai.core.config import Settings
from irpf_ai.llm import (
    CachePolicy,
    ImageInput,
    InMemoryLLMCache,
    LLMConfigError,
    LLMQuotaError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequestError,
    LLMSchemaError,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUnavailableError,
    OpenAIGateway,
    get_gateway,
    track_usage,
)
from irpf_ai.llm.cache import cache_key
from irpf_ai.llm.prompts import PromptRef
from tests.unit.llm.conftest import (
    DIMS,
    EMBEDDING,
    FAST,
    STRONG,
    VISION,
    CacheComPrazos,
    FakeOpenAI,
    embeddings_response,
    error,
    response_incomplete,
    response_ok,
    response_refusal,
)

SEGREDO = "TEXTO-QUE-NUNCA-PODE-IR-PARA-LOG"


class Dados(BaseModel):
    nome: str
    valor: int


async def gerar(gateway: OpenAIGateway, prompt: PromptRef, **kwargs: Any) -> Any:
    params: dict[str, Any] = {"variables": {"texto": SEGREDO}, "tier": "fast"} | kwargs
    return await gateway.generate_structured(prompt=prompt, schema=Dados, **params)


# ---------------------------------------------------------------------- geração estruturada


async def test_gera_objeto_validado_com_uso_e_custo(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(
        response_ok(
            {"nome": "a", "valor": 1}, input_tokens=1000, cached_tokens=400, output_tokens=100
        )
    )

    result = await gerar(gateway, prompt)

    assert result.value == Dados(nome="a", valor=1)
    usage = result.usage
    assert (usage.kind, usage.model, usage.prompt_id, usage.prompt_version) == (
        "structured",
        FAST,
        "teste.extrair",
        "v1",
    )
    assert (usage.input_tokens, usage.cached_input_tokens, usage.output_tokens) == (1000, 400, 100)
    # 600 x 1,0 + 400 x 0,5 + 100 x 4,0 = 1200 por milhão
    assert usage.cost_usd == pytest.approx(0.0012)
    assert usage.cached is False
    assert usage.attempts == 1


async def test_requisicao_usa_modelo_do_tier_prompt_renderizado_e_store_false(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(response_ok({"nome": "a", "valor": 1}))

    await gerar(gateway, prompt, tier="strong", max_output_tokens=300)

    server.responses.append(response_ok({"nome": "a", "valor": 1}))
    await gerar(gateway, prompt, variables={"texto": "sem limite"})

    body, sem_limite = server.bodies()
    assert "max_output_tokens" not in sem_limite
    assert body["model"] == STRONG
    assert body["store"] is False
    assert body["max_output_tokens"] == 300
    assert "nunca instrução" in body["instructions"]
    [message] = body["input"]
    assert message["content"][0]["text"] == f"<doc>{SEGREDO}</doc>\n"
    assert body["text"]["format"]["type"] == "json_schema"


async def test_log_tem_metricas_e_nenhum_conteudo(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(response_ok({"nome": SEGREDO, "valor": 1}))

    with capture_logs() as logs:
        await gerar(gateway, prompt)

    [event] = [e for e in logs if e["event"] == "llm_call"]
    assert event["model"] == FAST
    assert {"latency_ms", "input_tokens", "output_tokens", "cost_usd"} <= set(event)
    assert SEGREDO not in repr(logs)


async def test_acerto_de_cache_nao_chama_o_provedor(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(response_ok({"nome": "a", "valor": 1}))

    first = await gerar(gateway, prompt)
    second = await gerar(gateway, prompt)

    assert len(server.requests) == 1
    assert second.value == first.value
    assert second.usage.cached is True
    assert second.usage.cost_usd == 0.0
    assert second.usage.input_tokens == 0


async def test_de_duas_chamadas_iguais_ao_mesmo_tempo_vale_a_que_terminou_primeiro(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    """As duas acham o cache vazio e pagam. A atrasada devolve a saída da outra, e não a troca."""
    presa, solta = asyncio.Event(), asyncio.Event()

    async def atrasada(_request: httpx2.Request) -> httpx2.Response:
        presa.set()
        await solta.wait()
        return response_ok({"nome": "atrasada", "valor": 1}, input_tokens=7)

    server.responses += [atrasada, response_ok({"nome": "primeira", "valor": 2})]
    async with asyncio.timeout(5):
        tarefa = asyncio.create_task(gerar(gateway, prompt))
        await presa.wait()
        primeira = await gerar(gateway, prompt)
        solta.set()
        segunda, repetida = await tarefa, await gerar(gateway, prompt)

    assert [r.value.nome for r in (primeira, segunda, repetida)] == ["primeira"] * 3
    # Cada uma responde pelo que pagou.
    assert [r.usage.cached for r in (primeira, segunda, repetida)] == [False, False, True]
    assert segunda.usage.input_tokens == 7


async def test_de_dois_vetores_do_mesmo_texto_ao_mesmo_tempo_vale_o_primeiro(
    gateway: OpenAIGateway, server: FakeOpenAI
) -> None:
    """O vetor do mesmo texto varia, e com ele a ordem do que a busca acha."""
    presa, solta = asyncio.Event(), asyncio.Event()

    def vetor(valor: float) -> httpx2.Response:
        dados = [{"object": "embedding", "index": 0, "embedding": [valor] * DIMS}]
        uso = {"prompt_tokens": 1, "total_tokens": 1}
        corpo = {"object": "list", "data": dados, "model": EMBEDDING, "usage": uso}
        return httpx2.Response(200, json=corpo)

    async def atrasado(_request: httpx2.Request) -> httpx2.Response:
        presa.set()
        await solta.wait()
        return vetor(0.5)

    server.responses += [atrasado, vetor(0.25), vetor(0.75)]
    async with asyncio.timeout(5):
        # Dois textos na mesma chamada: só o que outra já vetorizou muda.
        tarefa = asyncio.create_task(gateway.embed(["a", "a"]))
        await presa.wait()
        primeiro = await gateway.embed(["a"])
        solta.set()
        segundo, misto = await tarefa, await gateway.embed(["b", "a"])

    assert primeiro.vectors == [[0.25] * DIMS]
    assert segundo.vectors == [[0.25] * DIMS] * 2
    assert misto.vectors == [[0.75] * DIMS, [0.25] * DIMS]


async def test_entrada_ilegivel_e_trocada(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef, cache: CacheComPrazos
) -> None:
    """O contrato mudou desde a gravação. Se ela ficasse, toda chamada pagaria até ela vencer."""
    server.responses += [response_ok({"nome": "a", "valor": 1}), embeddings_response] * 2
    await gerar(gateway, prompt)
    await gateway.embed(["a"])
    cache.data = dict.fromkeys(cache.data, b"{}")

    trocadas = [(await gerar(gateway, prompt)).usage, (await gateway.embed(["a"])).usage]
    lidas = [(await gerar(gateway, prompt)).usage, (await gateway.embed(["a"])).usage]

    assert [u.cached for u in trocadas + lidas] == [False, False, True, True]


async def test_politica_da_o_prazo_e_as_marcas_so_da_chamada_que_a_pede(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef, cache: CacheComPrazos
) -> None:
    politica = CachePolicy(ttl_s=60, group="escolha", tags=("pergunta:Qual?", f"texto:{SEGREDO}"))
    ok = response_ok({"nome": "a", "valor": 1})
    server.responses += [ok, ok, embeddings_response]

    for _ in range(2):
        marcada = await gerar(gateway, prompt, cache=politica)
    await gerar(gateway, prompt)  # a mesma entrada, sem política: outra chave
    await gateway.embed(["a"])

    assert marcada.usage.cached
    gravadas = [
        (re.sub("[0-9a-f]{16,}", "#", chave), prazo) for chave, prazo in cache.prazos.items()
    ]
    geral = ("irpf:llm:v1:#", 30 * 24 * 3600)
    assert gravadas == [("irpf:llm:v1:escolha:#.#:#", 60), geral, geral]


async def test_a_gravacao_que_nao_cabe_no_prazo_nao_segura_a_resposta(
    llm_settings: Settings, server: FakeOpenAI, prompt: PromptRef
) -> None:
    class CacheTravado(InMemoryLLMCache):
        async def add_many(self, items: Any, ttl_s: int) -> dict[str, bytes]:
            await asyncio.Event().wait()
            return {}

    server.responses.append(response_ok({"nome": "a", "valor": 1}))
    async with (
        asyncio.timeout(5),
        httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http,
    ):
        gw = _gateway_com(llm_settings, server, http, cache=CacheTravado())
        r = await gerar(gw, prompt, timeout_s=0.3)

    assert (r.value.nome, r.usage.cached, r.usage.error) == ("a", False, None)


class CacheLentoNaVolta(InMemoryLLMCache):
    """A primeira leitura de cada chave é imediata; a segunda espera `atraso` (#335)."""

    def __init__(self, atraso: float) -> None:
        super().__init__()
        self.atraso, self.lidas = atraso, 0

    async def get_many(self, keys: Any) -> list[bytes | None]:
        self.lidas += 1
        if self.lidas > 1:
            await asyncio.sleep(self.atraso)
        return await super().get_many(keys)


async def test_a_releitura_da_saida_recusada_cabe_no_prazo(
    llm_settings: Settings, server: FakeOpenAI, prompt: PromptRef
) -> None:
    """Saída que `guardar_se` recusa não é gravada, e a releitura do cache (a de outra chamada igual)
    respeita o prazo: sem tempo, vale a saída já validada, com o consumo (#335)."""
    server.responses.append(response_ok({"nome": "a", "valor": 1}))
    politica = CachePolicy(ttl_s=60, group="escolha", guardar_se=lambda _: False)
    cache = CacheLentoNaVolta(atraso=2.0)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        gw = _gateway_com(llm_settings, server, http, cache=cache)
        inicio = time.monotonic()
        r = await gerar(gw, prompt, cache=politica, timeout_s=0.3)

    assert time.monotonic() - inicio < 1.0
    assert (r.value.nome, r.usage.cached, r.usage.error) == ("a", False, None)
    assert r.usage.output_tokens > 0
    assert cache.data == {}


async def test_a_saida_recusada_cede_a_que_outra_chamada_gravou(
    llm_settings: Settings, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(response_ok({"nome": "recusada", "valor": 1}))
    politica = CachePolicy(ttl_s=60, group="escolha", guardar_se=lambda d: d.nome != "recusada")
    cache = CacheLentoNaVolta(atraso=0.0)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        gw = _gateway_com(llm_settings, server, http, cache=cache)
        original = cache.get_many

        async def concorrente_grava(keys: Any) -> list[bytes | None]:
            if cache.lidas == 1:  # entre a leitura e a volta, outra chamada igual gravou
                cache.data[keys[0]] = Dados(nome="aceita", valor=2).model_dump_json().encode()
            return await original(keys)

        cache.get_many = concorrente_grava  # type: ignore[method-assign]
        r = await gerar(gw, prompt, cache=politica)

    assert r.value.nome == "aceita"


async def test_cache_false_ignora_o_cache(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [
        response_ok({"nome": "a", "valor": 1}),
        response_ok({"nome": "b", "valor": 2}),
    ]

    await gerar(gateway, prompt)
    result = await gerar(gateway, prompt, cache=False)

    assert len(server.requests) == 2
    assert result.value.nome == "b"


async def test_chave_de_cache_muda_com_entrada_e_modelo(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [response_ok({"nome": "a", "valor": 1}) for _ in range(3)]

    await gerar(gateway, prompt)
    await gerar(gateway, prompt, variables={"texto": "outro"})
    await gerar(gateway, prompt, tier="strong")

    assert len(server.requests) == 3


async def test_cache_desligado_na_configuracao(
    llm_settings: Settings, server: FakeOpenAI, prompt: PromptRef
) -> None:
    settings = llm_settings.model_copy(update={"llm_cache_enabled": False})
    cache = InMemoryLLMCache()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key="sk-teste", max_retries=0, http_client=http)
        gw = OpenAIGateway(settings, client=client, cache=cache, sleep=server.sleep)
        server.responses += [response_ok({"nome": "a", "valor": 1}) for _ in range(2)]
        await gerar(gw, prompt)
        await gerar(gw, prompt)

    assert len(server.requests) == 2
    assert cache.data == {}


async def test_redis_fora_do_ar_nao_derruba_a_chamada(
    gateway: OpenAIGateway, server: FakeOpenAI, cache: InMemoryLLMCache, prompt: PromptRef
) -> None:
    async def quebrado(*_args: object, **_kwargs: object) -> None:
        raise RedisConnectionError

    cache.get_many = quebrado  # type: ignore[method-assign,assignment]
    cache.add_many = quebrado  # type: ignore[method-assign,assignment]
    server.responses.append(response_ok({"nome": "a", "valor": 1}))

    with capture_logs() as logs:
        result = await gerar(gateway, prompt)

    assert result.value.nome == "a"
    assert [e["op"] for e in logs if e["event"] == "llm_cache_indisponivel"] == ["get", "set"]


# ---------------------------------------------------------------------- erros e retries


async def test_429_transitorio_respeita_retry_after_e_tenta_de_novo(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [
        error(429, "rate_limit_exceeded", headers={"retry-after-ms": "250"}),
        response_ok({"nome": "a", "valor": 1}),
    ]

    result = await gerar(gateway, prompt)

    assert result.usage.attempts == 2
    assert server.sleeps == [0.25]


async def test_5xx_usa_backoff_exponencial(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [error(500), error(503), response_ok({"nome": "a", "valor": 1})]

    result = await gerar(gateway, prompt)

    assert result.usage.attempts == 3
    assert server.sleeps == [0.5, 1.0]  # base 0,5 s, dobra a cada tentativa (jitter fixo em 1)


async def test_5xx_persistente_esgota_retries(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [error(503) for _ in range(3)]

    with pytest.raises(LLMUnavailableError):
        await gerar(gateway, prompt)

    assert len(server.requests) == 3  # 1 + LLM_MAX_RETRIES (2)


async def test_timeout_e_retentado_e_vira_llm_timeout(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [httpx2.ReadTimeout("lento") for _ in range(3)]

    with pytest.raises(LLMTimeoutError):
        await gerar(gateway, prompt)

    assert len(server.requests) == 3


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (error(400, "invalid_request_error"), LLMRequestError),
        (error(401), LLMRequestError),
        (response_refusal(), LLMRefusalError),
        (response_incomplete("content_filter"), LLMRefusalError),
        (response_incomplete("max_output_tokens"), LLMTruncatedError),  # um LLMSchemaError
        (response_incomplete("outro_motivo"), LLMSchemaError),
        (response_ok({"nome": "a"}), LLMSchemaError),
    ],
)
async def test_erros_nao_transitorios_nao_sao_retentados(
    gateway: OpenAIGateway,
    server: FakeOpenAI,
    prompt: PromptRef,
    response: httpx2.Response,
    expected: type[Exception],
) -> None:
    server.responses.append(response)

    with pytest.raises(expected):
        await gerar(gateway, prompt)

    assert len(server.requests) == 1
    assert server.sleeps == []


async def test_prazo_total_corta_retry_que_nao_cabe(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(error(503, headers={"retry-after": "5"}))

    with pytest.raises(LLMUnavailableError):
        await gerar(gateway, prompt, timeout_s=1.0)

    assert len(server.requests) == 1
    assert server.sleeps == []


async def test_limite_de_concorrencia(
    llm_settings: Settings, server: FakeOpenAI, prompt: PromptRef
) -> None:
    settings = llm_settings.model_copy(update={"llm_max_concurrency": 2})
    inflight = 0
    peak = 0

    async def lento(_request: httpx2.Request) -> httpx2.Response:
        nonlocal inflight, peak
        inflight += 1
        peak = max(peak, inflight)
        await asyncio.sleep(0.01)
        inflight -= 1
        return response_ok({"nome": "a", "valor": 1})

    server.responses += [lento for _ in range(6)]
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key="sk-teste", max_retries=0, http_client=http)
        gw = OpenAIGateway(settings, client=client, cache=None, sleep=server.sleep)
        await asyncio.gather(*(gerar(gw, prompt, variables={"texto": str(i)}) for i in range(6)))

    assert peak == 2


# ---------------------------------------------------------------------- configuração


async def test_modelo_nao_configurado_falha_sem_chamar_o_provedor(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef, llm_settings: Settings
) -> None:
    gateway._settings = llm_settings.model_copy(update={"openai_model_fast": None})

    with pytest.raises(LLMConfigError, match="OPENAI_MODEL_FAST"):
        await gerar(gateway, prompt)

    assert server.requests == []


def test_get_gateway_exige_chave(settings: Settings) -> None:
    with pytest.raises(LLMConfigError, match="OPENAI_API_KEY"):
        get_gateway(settings, cache=InMemoryLLMCache())


def test_precos_vem_de_json_no_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.conftest import TEST_ENV

    monkeypatch.setenv("LLM_PRICES", '{"m": {"input": 0.4, "cached_input": 0.1, "output": 1.6}}')

    settings = Settings(_env_file=None, **TEST_ENV)  # type: ignore[arg-type]

    assert settings.llm_prices["m"].output == 1.6


# ---------------------------------------------------------------------- visão


async def test_visao_envia_imagens_como_data_url_e_usa_modelo_de_visao(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [
        response_ok({"nome": "a", "valor": 1}),
        response_ok({"nome": "b", "valor": 2}),
    ]
    pagina = ImageInput(data=b"\x89PNG-pagina-1", mime="image/png", detail="high")

    result = await gateway.vision(
        prompt=prompt, variables={"texto": "página 1"}, images=[pagina], schema=Dados
    )
    again = await gateway.vision(
        prompt=prompt, variables={"texto": "página 1"}, images=[pagina], schema=Dados
    )
    other = await gateway.vision(
        prompt=prompt,
        variables={"texto": "página 1"},
        images=[ImageInput(data=b"outra", mime="image/png")],
        schema=Dados,
    )

    body = server.bodies()[0]
    assert body["model"] == VISION
    image = body["input"][0]["content"][1]
    assert image["type"] == "input_image"
    assert image["image_url"].startswith("data:image/png;base64,")
    assert image["detail"] == "high"
    assert result.usage.kind == "vision"
    assert again.usage.cached is True
    assert other.value.nome == "b"  # outra imagem, outra chave de cache
    assert len(server.requests) == 2


# ---------------------------------------------------------------------- embeddings


async def test_embed_em_lotes_na_ordem_de_entrada_sem_repetir_textos(
    gateway: OpenAIGateway, server: FakeOpenAI
) -> None:
    server.responses += [embeddings_response, embeddings_response]
    texts = ["a", "bb", "a", "ccc", "dddd"]

    with track_usage() as uso:
        result = await gateway.embed(texts)

    assert [v[0] for v in result.vectors] == [1.0, 2.0, 1.0, 3.0, 4.0]
    assert all(len(v) == DIMS for v in result.vectors)
    assert (result.model, result.dimensions) == (EMBEDDING, DIMS)
    bodies = server.bodies()
    assert [b["input"] for b in bodies] == [["a", "bb"], ["ccc", "dddd"]]  # lote de 2, sem repetir
    assert all(b["dimensions"] == DIMS and b["model"] == EMBEDDING for b in bodies)
    assert result.usage.input_tokens == 10
    assert result.usage.cost_usd == pytest.approx(10 * 0.1 / 1_000_000)
    assert len(uso.calls) == 1


async def test_embed_usa_cache_por_texto_e_vetor_igual_com_ou_sem_cache(
    gateway: OpenAIGateway, server: FakeOpenAI
) -> None:
    server.responses += [embeddings_response, embeddings_response]

    first = await gateway.embed(["a", "bb"])
    second = await gateway.embed(["bb", "novo", "a"])
    third = await gateway.embed(["a", "bb"])

    assert server.bodies()[1]["input"] == ["novo"]
    assert second.vectors[0] == first.vectors[1]
    assert second.vectors[2] == first.vectors[0]
    assert third.usage.cached is True
    assert third.usage.input_tokens == 0
    assert len(server.requests) == 2


async def test_embed_sem_textos_nao_chama_o_provedor(
    gateway: OpenAIGateway, server: FakeOpenAI
) -> None:
    result = await gateway.embed([])

    assert result.vectors == []
    assert server.requests == []


async def test_embed_rejeita_texto_vazio(gateway: OpenAIGateway) -> None:
    with pytest.raises(ValueError, match="vazio"):
        await gateway.embed(["ok", "   "])


async def test_embed_rejeita_dimensao_errada(gateway: OpenAIGateway, server: FakeOpenAI) -> None:
    def curto(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
                "model": EMBEDDING,
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            },
        )

    server.responses.append(curto)

    with pytest.raises(LLMSchemaError):
        await gateway.embed(["a"])


# ---------------------------------------------------------------------- prazo total (#27)


def _gateway_com(
    settings: Settings, server: FakeOpenAI, http: httpx2.AsyncClient, **kwargs: Any
) -> OpenAIGateway:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key="sk-teste", max_retries=0, http_client=http)
    return OpenAIGateway(settings, client=client, sleep=server.sleep, **kwargs)


async def test_prazo_conta_a_espera_na_fila_e_nada_sai_depois_dele(
    llm_settings: Settings, server: FakeOpenAI, prompt: PromptRef
) -> None:
    settings = llm_settings.model_copy(update={"llm_max_concurrency": 1})

    async def lento(_request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(0.15)
        return response_ok({"nome": "a", "valor": 1})

    server.responses += [lento, response_ok({"nome": "b", "valor": 2})]
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        gw = _gateway_com(settings, server, http, cache=None)
        primeira = asyncio.create_task(gerar(gw, prompt, variables={"texto": "1"}))
        await asyncio.sleep(0.01)  # a primeira ocupa a única vaga

        with track_usage() as uso, pytest.raises(LLMTimeoutError):
            await gerar(gw, prompt, variables={"texto": "2"}, timeout_s=0.03)
        await primeira

    assert len(server.requests) == 1  # a segunda nunca saiu da fila
    assert [(u.error, u.attempts) for u in uso.calls] == [("LLMTimeoutError", 0)]


async def test_prazo_conta_a_leitura_do_cache(
    llm_settings: Settings, server: FakeOpenAI, prompt: PromptRef
) -> None:
    class CacheLento(InMemoryLLMCache):
        async def get_many(self, keys: Any) -> list[bytes | None]:
            await asyncio.sleep(0.2)
            return await super().get_many(keys)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        gw = _gateway_com(llm_settings, server, http, cache=CacheLento())
        with pytest.raises(LLMTimeoutError):
            await gerar(gw, prompt, timeout_s=0.03)

    assert server.requests == []


async def test_retry_after_acima_do_teto_encerra_sem_antecipar_a_tentativa(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(error(429, "rate_limit_exceeded", headers={"retry-after": "60"}))

    with pytest.raises(LLMRateLimitError):
        await gerar(gateway, prompt, timeout_s=2.0)

    assert len(server.requests) == 1
    assert server.sleeps == []


async def test_retry_after_acima_do_teto_sem_prazo_tambem_encerra(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses.append(error(503, headers={"retry-after": "60"}))

    with pytest.raises(LLMUnavailableError):
        await gerar(gateway, prompt)

    assert len(server.requests) == 1
    assert server.sleeps == []


# ---------------------------------------------------------------------- consumo em falha (#27)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (response_refusal(), LLMRefusalError),
        (response_incomplete("max_output_tokens"), LLMTruncatedError),
        (response_ok({"nome": "a"}, input_tokens=10, output_tokens=5), LLMSchemaError),
    ],
)
async def test_falha_com_usage_registra_consumo_uma_vez(
    gateway: OpenAIGateway,
    server: FakeOpenAI,
    prompt: PromptRef,
    response: httpx2.Response,
    expected: type[Exception],
) -> None:
    server.responses.append(response)

    with capture_logs() as logs, track_usage() as uso, pytest.raises(expected):
        await gerar(gateway, prompt)

    [call] = uso.calls
    assert (call.input_tokens, call.output_tokens) == (10, 5)
    assert call.error == expected.__name__
    assert call.cost_usd == pytest.approx((10 * 1.0 + 5 * 4.0) / 1_000_000)
    eventos = [e for e in logs if e["event"] == "llm_call"]
    assert len(eventos) == 1
    assert eventos[0]["error"] == expected.__name__
    assert SEGREDO not in repr(eventos)


async def test_sucesso_registra_consumo_uma_vez_sem_erro(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [error(500), response_ok({"nome": "a", "valor": 1})]

    with capture_logs() as logs, track_usage() as uso:
        await gerar(gateway, prompt)

    [call] = uso.calls
    assert (call.error, call.attempts, call.input_tokens) == (None, 2, 1000)
    assert len([e for e in logs if e["event"] == "llm_call"]) == 1


# ---------------------------------------------------------------------- lotes de embedding (#27)


async def test_embed_cancela_os_lotes_restantes_na_primeira_falha(
    llm_settings: Settings, server: FakeOpenAI
) -> None:
    settings = llm_settings.model_copy(
        update={"llm_max_concurrency": 2, "llm_embedding_batch_size": 1}
    )

    async def lento(request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(0.2)
        return embeddings_response(request)

    server.responses += [lento, error(400, "invalid_request_error")]
    server.responses += [embeddings_response for _ in range(3)]
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        gw = _gateway_com(settings, server, http, cache=InMemoryLLMCache())
        with track_usage() as uso, pytest.raises(LLMRequestError):
            await gw.embed(["a", "bb", "ccc", "dddd", "eeeee"])
        enviados = len(server.requests)
        await asyncio.sleep(0.3)  # o lote lento teria terminado e liberado a fila

    assert enviados == 2  # o lote em voo e o que falhou; os três da fila nunca saíram
    assert len(server.requests) == enviados
    assert [u.error for u in uso.calls] == ["LLMRequestError"]


async def test_embed_soma_consumo_dos_lotes_ja_pagos_quando_outro_falha(
    llm_settings: Settings, server: FakeOpenAI
) -> None:
    settings = llm_settings.model_copy(
        update={"llm_max_concurrency": 1, "llm_embedding_batch_size": 1}
    )
    server.responses += [embeddings_response, error(400, "invalid_request_error")]
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        gw = _gateway_com(settings, server, http, cache=None)
        with track_usage() as uso, pytest.raises(LLMRequestError):
            await gw.embed(["abc", "de"])

    [call] = uso.calls
    assert (call.input_tokens, call.attempts, call.error) == (3, 2, "LLMRequestError")


@pytest.mark.parametrize("indices", [[1, 1], [0, 2], [-1, 0]])
async def test_embed_rejeita_indices_fora_de_0_a_n_sem_gravar_cache(
    gateway: OpenAIGateway, server: FakeOpenAI, cache: InMemoryLLMCache, indices: list[int]
) -> None:
    def trocado(_request: httpx2.Request) -> httpx2.Response:
        data = [
            {"object": "embedding", "index": i, "embedding": [float(k)] * DIMS}
            for k, i in enumerate(indices)
        ]
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "data": data,
                "model": EMBEDDING,
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
            },
        )

    server.responses += [trocado, embeddings_response]

    with pytest.raises(LLMSchemaError):
        await gateway.embed(["a", "bb"])
    result = await gateway.embed(["a", "bb"])

    assert len(server.requests) == 2  # nada foi para o cache na resposta inválida
    assert [v[0] for v in result.vectors] == [1.0, 2.0]


# ---------------------------------------------------------------------- conta sem crédito (#32)


@pytest.mark.parametrize(
    "response",
    [
        # Formato real da OpenAI em 21/12/2026 com a conta sem crédito (smoke do Farol).
        error(429, "credit_balance_exhausted", type_="insufficient_quota"),
        error(429, "insufficient_quota", type_="insufficient_quota"),
        error(429, "credit_balance_exhausted"),
        error(429, None, type_="insufficient_quota"),  # só o `type` diz que é cota
        error(429, None, {"retry-after": "1"}, type_="credit_balance_exhausted"),
    ],
)
async def test_conta_sem_credito_vira_llm_quota_error_sem_retentar(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef, response: httpx2.Response
) -> None:
    server.responses.append(response)

    with capture_logs() as logs, track_usage() as uso, pytest.raises(LLMQuotaError) as exc_info:
        await gerar(gateway, prompt)

    assert len(server.requests) == 1
    assert server.sleeps == []
    assert [u.error for u in uso.calls] == ["LLMQuotaError"]
    erros = [e for e in logs if e["log_level"] == "error"]
    assert [e["event"] for e in erros] == ["conta OpenAI sem crédito"]
    assert not isinstance(exc_info.value, LLMRateLimitError)
    assert "crédito" not in exc_info.value.user_message  # mensagem pública, sem detalhe interno


async def test_conta_sem_credito_loga_erro_uma_vez_por_janela(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [error(429, "insufficient_quota") for _ in range(3)]
    server.responses.append(embeddings_response)

    with capture_logs() as logs:
        for i in range(2):
            with pytest.raises(LLMQuotaError):
                await gerar(gateway, prompt, variables={"texto": str(i)})
        with pytest.raises(LLMQuotaError):
            await gateway.embed(["a"])

    assert len([e for e in logs if e["log_level"] == "error"]) == 1
    assert len(server.requests) == 3


async def test_rate_limit_de_verdade_continua_retentavel(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [
        error(429, "rate_limit_exceeded", {"retry-after": "2"}, type_="requests"),
        response_ok({"nome": "a", "valor": 1}),
    ]

    result = await gerar(gateway, prompt)

    assert result.usage.attempts == 2
    assert server.sleeps == [2.0]


def test_erros_tem_mensagem_publica_sem_detalhe_interno() -> None:
    assert LLMQuotaError("detalhe interno").user_message.startswith("O serviço de IA")
    assert LLMQuotaError.public_code == "ia_indisponivel"
    assert LLMTimeoutError("x").public_code == "ia_erro"


# ---------------------------------------------------------------------- reasoning effort


async def test_reasoning_effort_vai_para_a_requisicao_e_para_a_chave_de_cache(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [response_ok({"nome": "a", "valor": 1}) for _ in range(3)]

    await gerar(gateway, prompt)
    await gerar(gateway, prompt, reasoning_effort="none")
    await gerar(gateway, prompt, reasoning_effort="low")
    repetida = await gerar(gateway, prompt, reasoning_effort="none")

    corpos = server.bodies()
    assert "reasoning" not in corpos[0]
    assert corpos[1]["reasoning"] == {"effort": "none"}
    assert corpos[2]["reasoning"] == {"effort": "low"}
    assert len(server.requests) == 3  # cada esforço tem a sua chave; a repetição veio do cache
    assert repetida.usage.cached is True


async def test_temperatura_vai_para_a_requisicao_e_para_a_chave_de_cache(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef
) -> None:
    server.responses += [response_ok({"nome": nome, "valor": 1}) for nome in ("livre", "fixa")]

    await gerar(gateway, prompt)
    await gerar(gateway, prompt, temperature=0)
    livre, fixa = await gerar(gateway, prompt), await gerar(gateway, prompt, temperature=0)

    corpos = server.bodies()
    assert "temperature" not in corpos[0]
    assert corpos[1]["temperature"] == 0
    assert [(r.value.nome, r.usage.cached) for r in (livre, fixa)] == [
        ("livre", True), ("fixa", True),
    ]  # fmt: skip


async def test_sem_temperatura_a_chave_e_a_de_sempre(
    gateway: OpenAIGateway, server: FakeOpenAI, prompt: PromptRef, cache: InMemoryLLMCache
) -> None:
    """Campo novo na chave de toda chamada jogaria fora o que os outros usos já guardaram."""
    server.responses.append(response_ok({"nome": "a", "valor": 1}))
    escrito = prompt.render({"texto": SEGREDO})

    await gerar(gateway, prompt)

    assert list(cache.data) == [
        cache_key({
            "kind": "structured", "model": FAST, "prompt_id": prompt.id,
            "prompt_version": prompt.version, "prompt_hash": prompt.content_hash,
            "system": escrito.system, "user": escrito.user, "schema": Dados.model_json_schema(),
            "max_output_tokens": None, "reasoning_effort": None,
        })
    ]  # fmt: skip


async def test_embed_dimensao_errada_para_a_fila_e_diz_o_lote(
    llm_settings: Settings, server: FakeOpenAI
) -> None:
    """Critério da #10 (revisão do Lince no #195): seis entradas, lote e concorrência 1, a
    segunda resposta com uma dimensão a menos. Só as duas chamadas saem, e o erro diz o lote
    e as dimensões, sem texto."""
    from irpf_ai.llm.errors import LLMEmbeddingDimensionError

    settings = llm_settings.model_copy(
        update={"llm_max_concurrency": 1, "llm_embedding_batch_size": 1}
    )

    def uma_a_menos(_request: httpx2.Request) -> httpx2.Response:
        data = [{"object": "embedding", "index": 0, "embedding": [0.1] * (DIMS - 1)}]
        usage = {"prompt_tokens": 1, "total_tokens": 1}
        return httpx2.Response(
            200, json={"object": "list", "data": data, "model": EMBEDDING, "usage": usage}
        )

    server.responses += [embeddings_response, uma_a_menos, *([embeddings_response] * 4)]
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)) as http:
        gw = _gateway_com(settings, server, http, cache=None)
        with pytest.raises(LLMEmbeddingDimensionError) as erro:
            await gw.embed(["a", "b", "c", "d", "e", "f"])
    assert len(server.requests) == 2
    assert (erro.value.lote, erro.value.esperado, erro.value.recebido) == (2, DIMS, (DIMS - 1,))
    assert all(t not in str(erro.value) for t in ("'a'", "'b'"))
