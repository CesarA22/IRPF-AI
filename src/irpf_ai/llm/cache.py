"""Cache exato das chamadas ao LLM.

A chave é o SHA-256 de um JSON canônico com tudo o que muda a resposta: tipo de chamada,
modelo, id/versão/hash do prompt, entrada renderizada, schema e imagens. Falha do cache nunca
derruba a chamada: o gateway registra o aviso e segue sem cache.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Protocol

from redis.asyncio import Redis

KEY_PREFIX = "irpf:llm:v1:"


def cache_key(parts: Mapping[str, object]) -> str:
    canonical = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return KEY_PREFIX + hashlib.sha256(canonical.encode()).hexdigest()


class LLMCache(Protocol):
    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]: ...

    async def set_many(self, items: Mapping[str, bytes], ttl_s: int) -> None: ...

    async def aclose(self) -> None: ...


class RedisLLMCache:
    """Cache em Redis. Se `owns_client`, fecha a conexão em `aclose`."""

    def __init__(self, client: Redis, *, owns_client: bool = False) -> None:
        self._client = client
        self._owns_client = owns_client

    @classmethod
    def from_url(cls, url: str, *, socket_timeout_s: float = 2.0) -> "RedisLLMCache":
        """Timeouts curtos: Redis lento vira falha de cache (a chamada segue), não espera."""
        client = Redis.from_url(
            url, socket_timeout=socket_timeout_s, socket_connect_timeout=socket_timeout_s
        )
        return cls(client, owns_client=True)

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        if not keys:
            return []
        values: list[bytes | str | None] = await self._client.mget(list(keys))
        return [v.encode() if isinstance(v, str) else v for v in values]

    async def set_many(self, items: Mapping[str, bytes], ttl_s: int) -> None:
        if not items:
            return
        async with self._client.pipeline(transaction=False) as pipe:
            for key, value in items.items():
                pipe.set(key, value, ex=ttl_s)
            await pipe.execute()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class InMemoryLLMCache:
    """Cache em memória, sem TTL. Para testes e execuções locais sem Redis."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        return [self.data.get(key) for key in keys]

    async def set_many(self, items: Mapping[str, bytes], ttl_s: int) -> None:
        self.data.update(items)

    async def aclose(self) -> None:
        return None
