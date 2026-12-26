"""Memória de conversa do chat em Redis: os últimos N turnos, com TTL.

Uma lista por conversa (`chat:conv:<id>`), um turno JSON por item, do mais antigo para o mais
novo. Gravar é `RPUSH` + `LTRIM` (só os últimos N) + `EXPIRE`, numa transação: a conversa
expira `ttl_s` depois do último turno. O conteúdo já chega sanitizado (CPF pseudonimizado)
pelo `ChatService`; aqui não entra texto cru.
"""

from collections.abc import Sequence

from pydantic import ValidationError
from redis.asyncio import Redis

from irpf_ai.agents.contract import Turn
from irpf_ai.core.logging import get_logger

log = get_logger(__name__)

KEY_PREFIX = "chat:conv:"


class RedisConversationMemory:
    def __init__(self, redis: Redis, *, max_turns: int, ttl_s: int) -> None:
        if max_turns <= 0 or ttl_s <= 0:
            msg = "max_turns e ttl_s precisam ser positivos"
            raise ValueError(msg)
        self._redis = redis
        self._max_turns = max_turns
        self._ttl_s = ttl_s

    @staticmethod
    def key(conversation_id: str) -> str:
        return KEY_PREFIX + conversation_id

    async def history(self, conversation_id: str) -> list[Turn]:
        itens: list[bytes | str] = await self._redis.lrange(
            self.key(conversation_id), -self._max_turns, -1
        )
        turnos: list[Turn] = []
        for item in itens:
            try:
                turnos.append(Turn.model_validate_json(item))
            except ValidationError:
                # Item corrompido não derruba a conversa: segue sem ele.
                log.warning("chat_memoria_item_invalido")
        return turnos

    async def append(self, conversation_id: str, turns: Sequence[Turn]) -> None:
        if not turns:
            return
        chave = self.key(conversation_id)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.rpush(chave, *(turno.model_dump_json() for turno in turns))
            pipe.ltrim(chave, -self._max_turns, -1)
            pipe.expire(chave, self._ttl_s)
            await pipe.execute()
