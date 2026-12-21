"""Sessões no Redis real: token só como hash, expiração deslizante e bloqueio por falhas."""

import hashlib
import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from irpf_ai.api.session import RedisSessionStore

pytestmark = pytest.mark.integration


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    try:
        yield client
    finally:
        await client.aclose()


async def test_token_fica_so_como_hash_e_expiracao_desliza(redis: Redis) -> None:
    store = RedisSessionStore(redis, ttl_s=100, max_falhas=3, janela_s=60)
    sessao = await store.criar("escritorio")
    chave = "sessao:" + hashlib.sha256(sessao.token.encode()).hexdigest()
    try:
        assert await redis.exists(chave)
        assert sessao.token not in str(await redis.get(chave))
        await redis.expire(chave, 10)

        assert await store.obter(sessao.token) == sessao
        assert await redis.ttl(chave) > 10  # a leitura renovou a expiração

        await store.apagar(sessao.token)
        assert await store.obter(sessao.token) is None
    finally:
        await redis.delete(chave)


async def test_falhas_bloqueiam_ate_a_janela_passar(redis: Redis) -> None:
    store = RedisSessionStore(redis, ttl_s=100, max_falhas=3, janela_s=60)
    ip = f"ip-de-teste-{uuid.uuid4().hex}"
    try:
        for _ in range(2):
            await store.registrar_falha(ip)
        assert await store.bloqueio_s(ip) == 0

        await store.registrar_falha(ip)
        assert 0 < await store.bloqueio_s(ip) <= 60

        await store.limpar_falhas(ip)
        assert await store.bloqueio_s(ip) == 0
    finally:
        await redis.delete(f"login:falhas:{ip}")
