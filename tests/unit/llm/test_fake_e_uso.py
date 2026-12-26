import asyncio
import math

import pytest
from pydantic import BaseModel

from irpf_ai.core.config import ModelPrice
from irpf_ai.llm import (
    FakeCall,
    FakeLLMGateway,
    ImageInput,
    LLMConfigError,
    LLMGateway,
    LLMTimeoutError,
    estimate_cost,
    track_usage,
)
from irpf_ai.llm.prompts import PromptRef


class Saida(BaseModel):
    resposta: str


def test_fake_satisfaz_o_protocolo() -> None:
    gateway: LLMGateway = FakeLLMGateway()

    assert gateway is not None


@pytest.mark.parametrize(
    "registrada",
    [Saida(resposta="ok"), {"resposta": "ok"}, lambda call: {"resposta": "ok"}],
)
async def test_fake_devolve_resposta_registrada(prompt: PromptRef, registrada: object) -> None:
    fake = FakeLLMGateway({"teste.extrair": registrada})  # type: ignore[dict-item]

    result = await fake.generate_structured(
        prompt=prompt, variables={"texto": "t"}, schema=Saida, tier="fast"
    )

    assert result.value == Saida(resposta="ok")
    assert result.usage.cost_usd == 0.0
    [call] = fake.calls_for("teste.extrair")
    assert call.rendered is not None
    assert call.rendered.user == "<doc>t</doc>\n"
    assert call.tier == "fast"


async def test_fake_callable_recebe_a_chamada(prompt: PromptRef) -> None:
    def responder(call: FakeCall) -> Saida:
        return Saida(resposta=str(call.variables["texto"]).upper())

    fake = FakeLLMGateway({"teste.extrair": responder})

    result = await fake.generate_structured(
        prompt=prompt, variables={"texto": "abc"}, schema=Saida, tier="strong"
    )

    assert result.value.resposta == "ABC"


async def test_fake_levanta_excecao_registrada(prompt: PromptRef) -> None:
    fake = FakeLLMGateway({"teste.extrair": LLMTimeoutError("simulado")})

    with pytest.raises(LLMTimeoutError):
        await fake.generate_structured(
            prompt=prompt, variables={"texto": "t"}, schema=Saida, tier="fast"
        )


async def test_fake_sem_resposta_registrada_falha(prompt: PromptRef) -> None:
    with pytest.raises(LLMConfigError, match=r"teste\.extrair"):
        await FakeLLMGateway().generate_structured(
            prompt=prompt, variables={"texto": "t"}, schema=Saida, tier="fast"
        )


async def test_fake_valida_variaveis_do_prompt(prompt: PromptRef) -> None:
    fake = FakeLLMGateway({"teste.extrair": {"resposta": "ok"}})

    with pytest.raises(LLMConfigError, match="faltam"):
        await fake.generate_structured(prompt=prompt, variables={}, schema=Saida, tier="fast")


async def test_fake_visao_registra_imagens(prompt: PromptRef) -> None:
    fake = FakeLLMGateway({"teste.extrair": {"resposta": "ok"}})
    pagina = ImageInput(data=b"img", mime="image/png")

    await fake.vision(prompt=prompt, variables={"texto": "t"}, images=[pagina], schema=Saida)

    assert fake.calls[0].images == (pagina,)
    assert fake.calls[0].kind == "vision"


async def test_fake_embed_deterministico_unitario_e_na_dimensao() -> None:
    fake = FakeLLMGateway(embedding_dimensions=16, vectors={"fixo": [1.0] + [0.0] * 15})

    a = await fake.embed(["dividendos", "dividendos", "imóvel", "fixo"])
    b = await FakeLLMGateway(embedding_dimensions=16).embed(["dividendos"])

    assert a.vectors[0] == a.vectors[1] == b.vectors[0]
    assert a.vectors[0] != a.vectors[2]
    assert all(len(v) == 16 for v in a.vectors)
    assert math.isclose(math.sqrt(sum(x * x for x in a.vectors[0])), 1.0)
    assert a.vectors[3][0] == 1.0
    assert fake.calls[0].texts == ("dividendos", "dividendos", "imóvel", "fixo")


def test_custo_com_tokens_em_cache_e_modelo_sem_preco() -> None:
    prices = {"m": ModelPrice(input=2.0, cached_input=0.5, output=8.0)}

    assert estimate_cost(
        prices, "m", input_tokens=1_000_000, cached_input_tokens=500_000, output_tokens=250_000
    ) == pytest.approx(1.0 + 0.25 + 2.0)
    assert estimate_cost(prices, "outro", input_tokens=10) is None
    sem_cache = {"m": ModelPrice(input=2.0)}
    assert estimate_cost(sem_cache, "m", input_tokens=1_000_000, cached_input_tokens=10) == 2.0


async def test_track_usage_soma_chamadas_em_tarefas_e_escopos_aninhados(prompt: PromptRef) -> None:
    fake = FakeLLMGateway({"teste.extrair": {"resposta": "ok"}})

    with track_usage() as externo:
        await fake.embed(["a"])
        with track_usage() as interno:
            await asyncio.gather(
                fake.generate_structured(
                    prompt=prompt, variables={"texto": "1"}, schema=Saida, tier="fast"
                ),
                fake.generate_structured(
                    prompt=prompt, variables={"texto": "2"}, schema=Saida, tier="fast"
                ),
            )
    await fake.embed(["fora do escopo"])

    assert len(interno.calls) == 2
    assert len(externo.calls) == 3
    assert externo.total_cost_usd == 0.0
    assert externo.unpriced_calls == 0
    assert externo.input_tokens > 0


def test_prompts_do_repositorio_carregam() -> None:
    from pathlib import Path

    from irpf_ai.llm import load_prompt

    raiz = Path(__file__).parents[3] / "prompts"
    for path in raiz.rglob("*.v*.yaml"):
        rel = path.relative_to(raiz)
        nome, versao = rel.name.removesuffix(".yaml").rsplit(".", 1)
        prompt_id = ".".join([*rel.parent.parts, nome])
        assert load_prompt(prompt_id, versao, prompts_dir=raiz).version == versao


async def test_fake_registra_o_reasoning_effort_e_a_temperatura(prompt: PromptRef) -> None:
    class Saida(BaseModel):
        nome: str

    fake = FakeLLMGateway({"teste.extrair": {"nome": "a"}})

    await fake.generate_structured(prompt=prompt, variables={"texto": "b"}, schema=Saida,
                                   tier="fast", reasoning_effort="none", temperature=0)  # fmt: skip

    assert (fake.calls[0].reasoning_effort, fake.calls[0].temperature) == ("none", 0)
