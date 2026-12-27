"""Sessões no Redis real: token só como hash, expiração deslizante e bloqueio por falhas."""

import hashlib
import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from irpf_ai.api.session import RedisSessionStore
from irpf_ai.core.config import Settings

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


def test_uso_continuo_mantem_a_sessao_alem_do_ttl_inicial(integration_settings: Settings) -> None:
    import time

    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from irpf_ai.api.app import create_app
    from irpf_ai.api.chat_service import NoAudit, NoMemory

    config = integration_settings.model_copy(
        update={"app_user": "u", "app_password": SecretStr("senha-de-teste"), "session_ttl_s": 2}
    )
    app = create_app(config, chat_memory=NoMemory(), chat_audit=NoAudit())
    # https: o cookie é Secure; o cliente (httpx) respeita Max-Age e Expires. O peer é único: a
    # chave de falhas de login é por peer, e o "testclient" de todo TestClient é de qualquer
    # execução no mesmo Redis (rodada 1 do Lince no PR #296).
    peer = (f"teste-{uuid.uuid4().hex}", 50000)
    with TestClient(app, base_url="https://testserver", client=peer) as client:
        login = client.post("/v1/sessao", json={"usuario": "u", "senha": "senha-de-teste"})
        assert login.status_code == 200
        for _ in range(3):  # 3 x 1,2 s = 3,6 s, bem além do TTL inicial de 2 s
            time.sleep(1.2)
            assert client.get("/v1/sessao").status_code == 200
        time.sleep(2.5)  # parado além do TTL: o servidor expira
        assert client.get("/v1/sessao").status_code == 401
