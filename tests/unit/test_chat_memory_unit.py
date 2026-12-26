import pytest

from irpf_ai.cache.memory import RedisConversationMemory


@pytest.mark.parametrize(("max_turns", "ttl_s"), [(0, 10), (10, 0), (-1, 10)])
def test_parametros_precisam_ser_positivos(max_turns: int, ttl_s: int) -> None:
    with pytest.raises(ValueError, match="positivos"):
        RedisConversationMemory(object(), max_turns=max_turns, ttl_s=ttl_s)  # type: ignore[arg-type]


async def test_gravar_nada_nao_toca_no_redis() -> None:
    memoria = RedisConversationMemory(object(), max_turns=4, ttl_s=60)  # type: ignore[arg-type]
    await memoria.append("c" * 32, [])  # objeto sem métodos: falharia se chamasse o Redis
