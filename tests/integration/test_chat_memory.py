"""Memória de conversa contra um Redis real, isolada e pelo /v1/chat de ponta a ponta."""

import time
from collections.abc import AsyncIterator, Iterator

import pytest
import redis as redis_sync
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from irpf_ai.agents.contract import AgentEvent, AnswerRequest, Turn
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.cache.memory import RedisConversationMemory
from irpf_ai.core.config import Settings

pytestmark = pytest.mark.integration

CONVERSA = "a" * 32
OUTRA = "b" * 32


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    await client.flushdb()
    try:
        yield client
    finally:
        await client.flushdb()
        await client.aclose()


def _turnos(n: int) -> list[Turn]:
    return [Turn(role="user" if i % 2 == 0 else "assistant", content=f"t{i}") for i in range(n)]


async def test_grava_e_le_na_ordem(redis: Redis) -> None:
    memoria = RedisConversationMemory(redis, max_turns=10, ttl_s=60)

    await memoria.append(CONVERSA, _turnos(2))
    await memoria.append(CONVERSA, _turnos(4)[2:])

    assert await memoria.history(CONVERSA) == _turnos(4)
    assert await memoria.history(OUTRA) == []


async def test_guarda_so_os_ultimos_n_turnos(redis: Redis) -> None:
    memoria = RedisConversationMemory(redis, max_turns=3, ttl_s=60)

    for turno in _turnos(7):
        await memoria.append(CONVERSA, [turno])

    assert await memoria.history(CONVERSA) == _turnos(7)[-3:]
    assert await redis.llen(RedisConversationMemory.key(CONVERSA)) == 3


async def test_conversa_expira_depois_do_ultimo_turno(redis: Redis) -> None:
    memoria = RedisConversationMemory(redis, max_turns=4, ttl_s=120)

    await memoria.append(CONVERSA, _turnos(1))

    assert 0 < await redis.ttl(RedisConversationMemory.key(CONVERSA)) <= 120


async def test_item_corrompido_e_ignorado(redis: Redis) -> None:
    memoria = RedisConversationMemory(redis, max_turns=4, ttl_s=60)
    await memoria.append(CONVERSA, _turnos(1))
    await redis.rpush(RedisConversationMemory.key(CONVERSA), b"{nao e json")

    assert await memoria.history(CONVERSA) == _turnos(1)


class _Gravador:
    def __init__(self) -> None:
        self.historicos: list[list[Turn]] = []

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.historicos.append(list(request.history))
        async for evento in StubAnswerAgent().answer(request):
            yield evento


@pytest.fixture
def cliente(
    integration_settings: Settings, redis_url: str
) -> Iterator[tuple[TestClient, _Gravador]]:
    redis_sync.Redis.from_url(redis_url).flushdb()
    agente = _Gravador()
    with TestClient(create_app(integration_settings, answer_agent=agente)) as client:
        yield client, agente


def _esperar_turnos(redis_url: str, conversa: str, n: int) -> list[bytes]:
    # Memória e auditoria são gravadas em segundo plano depois do `done`.
    cliente = redis_sync.Redis.from_url(redis_url)
    limite = time.monotonic() + 5
    while time.monotonic() < limite:
        itens: list[bytes] = cliente.lrange(RedisConversationMemory.key(conversa), 0, -1)  # type: ignore[assignment]
        if len(itens) >= n:
            return itens
        time.sleep(0.05)
    raise AssertionError("a memória não foi gravada a tempo")


def test_segunda_pergunta_recebe_o_historico_sanitizado(
    cliente: tuple[TestClient, _Gravador], redis_url: str
) -> None:
    client, agente = cliente

    primeira = client.post("/v1/chat", json={"question": "documentos do 529.982.247-25"})
    conversa = primeira.headers["x-conversation-id"]
    itens = _esperar_turnos(redis_url, conversa, 2)
    client.post("/v1/chat", json={"question": "e agora?", "conversation_id": conversa})

    assert agente.historicos[0] == []
    historico = agente.historicos[1]
    assert [t.role for t in historico] == ["user", "assistant"]
    assert historico[0].content.startswith("documentos do <cpf:")
    bruto = b"".join(itens)
    assert b"529.982.247-25" not in bruto
    assert b"52998224725" not in bruto
