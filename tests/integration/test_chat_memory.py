"""Memória de conversa contra um Redis real, isolada e pelo /v1/chat de ponta a ponta.

O Redis de teste pode ser compartilhado (`TEST_REDIS_URL`): nada de `flushdb`. Cada teste usa
ids próprios e apaga só as chaves que criou; um sentinela confere que chaves alheias ficam.
"""

import time
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
import redis as redis_sync
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from irpf_ai.agents.contract import AgentEvent, AnswerRequest, Turn
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoConversas
from irpf_ai.cache.memory import RedisConversationMemory
from irpf_ai.core.config import Settings
from tests.conftest import SESSAO_DE_TESTE, liberar_sessao

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def sentinela(redis_url: str) -> Iterator[None]:
    """Chave de "outra fixture": precisa sobreviver à preparação e à limpeza dos testes."""
    cliente = redis_sync.Redis.from_url(redis_url)
    chave = f"sentinela:{uuid.uuid4().hex}"
    cliente.set(chave, "alheia")
    try:
        yield
        assert cliente.get(chave) == b"alheia", "o teste apagou uma chave que não era dele"
    finally:
        cliente.delete(chave)
        cliente.close()


@pytest.fixture
def conversas(redis_url: str) -> Iterator[list[str]]:
    """Ids de conversa usados pelo teste; só as chaves deles são apagadas no fim."""
    usadas: list[str] = []
    yield usadas
    cliente = redis_sync.Redis.from_url(redis_url)
    try:
        if usadas:
            cliente.delete(*(RedisConversationMemory.key(c) for c in usadas))
    finally:
        cliente.close()


def _nova(conversas: list[str]) -> str:
    conversa = uuid.uuid4().hex
    conversas.append(conversa)
    return conversa


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    try:
        yield client
    finally:
        await client.aclose()


def _turnos(n: int) -> list[Turn]:
    return [Turn(role="user" if i % 2 == 0 else "assistant", content=f"t{i}") for i in range(n)]


async def test_grava_e_le_na_ordem(redis: Redis, conversas: list[str]) -> None:
    memoria = RedisConversationMemory(redis, max_turns=10, ttl_s=60)
    conversa, outra = _nova(conversas), _nova(conversas)

    await memoria.append(conversa, _turnos(2))
    await memoria.append(conversa, _turnos(4)[2:])

    assert await memoria.history(conversa) == _turnos(4)
    assert await memoria.history(outra) == []


async def test_guarda_so_os_ultimos_n_turnos(redis: Redis, conversas: list[str]) -> None:
    memoria = RedisConversationMemory(redis, max_turns=3, ttl_s=60)
    conversa = _nova(conversas)

    for turno in _turnos(7):
        await memoria.append(conversa, [turno])

    assert await memoria.history(conversa) == _turnos(7)[-3:]
    assert await redis.llen(RedisConversationMemory.key(conversa)) == 3


async def test_conversa_expira_depois_do_ultimo_turno(redis: Redis, conversas: list[str]) -> None:
    memoria = RedisConversationMemory(redis, max_turns=4, ttl_s=120)
    conversa = _nova(conversas)

    await memoria.append(conversa, _turnos(1))

    assert 0 < await redis.ttl(RedisConversationMemory.key(conversa)) <= 120


async def test_item_corrompido_e_ignorado(redis: Redis, conversas: list[str]) -> None:
    memoria = RedisConversationMemory(redis, max_turns=4, ttl_s=60)
    conversa = _nova(conversas)
    await memoria.append(conversa, _turnos(1))
    await redis.rpush(RedisConversationMemory.key(conversa), b"{nao e json")

    assert await memoria.history(conversa) == _turnos(1)


class _Gravador:
    def __init__(self) -> None:
        self.historicos: list[list[Turn]] = []

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.historicos.append(list(request.history))
        async for evento in StubAnswerAgent().answer(request):
            yield evento


@pytest.fixture
def cliente(integration_settings: Settings) -> Iterator[tuple[TestClient, _Gravador]]:
    agente = _Gravador()
    # Sem auditoria: o Postgres da sessão pode ser compartilhado, e o teste é da memória (#289).
    app = liberar_sessao(
        create_app(
            integration_settings,
            answer_agent=agente,
            chat_conversas=NoConversas(),
            chat_audit=NoAudit(),
        )
    )
    with TestClient(app) as client:
        yield client, agente


def test_perguntas_seguidas_recebem_o_historico_na_ordem_e_sanitizado(
    cliente: tuple[TestClient, _Gravador], redis_url: str, conversas: list[str]
) -> None:
    client, agente = cliente

    primeira = client.post("/v1/chat", json={"question": "documentos do 529.982.247-25"})
    conversa = primeira.headers["x-conversation-id"]
    conversas.append(
        f"{SESSAO_DE_TESTE.conta_id}:{conversa}"
    )  # criada pelo servidor: entra na limpeza deste teste
    # Sem esperar a gravação: a segunda pergunta tem de encontrá-la pendente e aguardar.
    client.post("/v1/chat", json={"question": "e agora?", "conversation_id": conversa})

    assert agente.historicos[0] == []
    historico = agente.historicos[1]
    assert [t.role for t in historico] == ["user", "assistant"]
    assert historico[0].content.startswith("documentos do <cpf:")

    bruto = redis_sync.Redis.from_url(redis_url)
    limite = time.monotonic() + 5  # a segunda gravação também é em segundo plano
    itens: list[bytes] = []
    while len(itens) < 4 and time.monotonic() < limite:
        itens = bruto.lrange(RedisConversationMemory.key(conversas[-1]), 0, -1)  # type: ignore[assignment]
        time.sleep(0.05)
    bruto.close()
    perguntas = [Turn.model_validate_json(i).content for i in itens[::2]]
    assert perguntas[1] == "e agora?"  # ordem preservada
    assert b"529.982.247-25" not in b"".join(itens)
    assert b"52998224725" not in b"".join(itens)
