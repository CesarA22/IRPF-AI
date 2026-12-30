"""Cache exato das chamadas ao LLM.

A chave é o SHA-256 de um JSON canônico com tudo o que muda a resposta: tipo de chamada,
modelo, id/versão/hash do prompt, entrada renderizada, schema e imagens. Falha do cache nunca
derruba a chamada: o gateway registra o aviso e segue sem cache.

A primeira saída gravada vale até vencer. Duas chamadas iguais ao mesmo tempo acham o cache vazio, e a
que termina depois responde com a saída da outra, em vez de trocá-la (`add_many`). Com
`CachePolicy.guardar_se`, só fica guardada a saída que o predicado aceita; a recusada não é gravada,
mas a chamada responde com a que outra tiver gravado nesse meio-tempo.
"""

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from redis.asyncio import Redis

KEY_PREFIX = "irpf:llm:v1:"


@dataclass(frozen=True, slots=True)
class CachePolicy:
    """Cache com prazo próprio e que se pode limpar (`RedisLLMCache.purge`). `tags` diz do que a
    entrada trata e vai só em hash, no nome da chave. `group` vai em claro: use uma palavra fixa."""

    ttl_s: int
    group: str
    tags: tuple[str, ...] = ()
    # Recebe a saída validada: False, e ela não é gravada (a próxima chamada igual lê de novo).
    guardar_se: Callable[[Any], bool] | None = field(default=None, compare=False)


def _tag(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def cache_key(parts: Mapping[str, object], policy: CachePolicy | None = None) -> str:
    canonical = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    name = hashlib.sha256(canonical.encode()).hexdigest()
    if policy is not None:
        name = f"{policy.group}:{'.'.join(map(_tag, policy.tags))}:{name}"
    return KEY_PREFIX + name


class LLMCache(Protocol):
    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]: ...

    async def add_many(self, items: Mapping[str, bytes], ttl_s: int) -> dict[str, bytes]:
        """Grava só as chaves que faltam e devolve o que já estava nas outras."""
        ...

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

    async def add_many(self, items: Mapping[str, bytes], ttl_s: int) -> dict[str, bytes]:
        if not items:
            return {}
        async with self._client.pipeline(transaction=False) as pipe:
            for key, value in items.items():
                # NX com GET só existe a partir do Redis 7.
                pipe.set(key, value, ex=ttl_s, nx=True, get=True)
            found: list[bytes | str | None] = await pipe.execute()
        return {
            key: v.encode() if isinstance(v, str) else v
            for key, v in zip(items, found, strict=True)
            if v is not None
        }

    async def set_many(self, items: Mapping[str, bytes], ttl_s: int) -> None:
        if not items:
            return
        async with self._client.pipeline(transaction=False) as pipe:
            for key, value in items.items():
                pipe.set(key, value, ex=ttl_s)
            await pipe.execute()

    async def purge(self, group: str, tags: Iterable[str] = ()) -> int:
        """Apaga as entradas do grupo que têm todas as `tags` (sem nenhuma, o grupo inteiro) e diz
        quantas eram."""
        prefix, wanted = f"{KEY_PREFIX}{group}:", {_tag(t) for t in tags}
        found: set[str] = set()
        async for key in self._client.scan_iter(match=f"{prefix}*", count=1000):
            name = key.decode() if isinstance(key, bytes) else key
            if wanted <= set(name.removeprefix(prefix).split(":")[0].split(".")):
                found.add(name)
        return int(await self._client.unlink(*found)) if found else 0

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class InMemoryLLMCache:
    """Cache em memória, sem TTL. Para testes e execuções locais sem Redis."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        return [self.data.get(key) for key in keys]

    async def add_many(self, items: Mapping[str, bytes], ttl_s: int) -> dict[str, bytes]:
        found = {key: self.data[key] for key in items if key in self.data}
        self.data.update({key: value for key, value in items.items() if key not in found})
        return found

    async def set_many(self, items: Mapping[str, bytes], ttl_s: int) -> None:
        self.data.update(items)

    async def aclose(self) -> None:
        return None
