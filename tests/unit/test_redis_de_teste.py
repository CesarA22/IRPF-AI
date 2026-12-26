"""Os testes de integração gravam e apagam no Redis: só num desta máquina ou num container deles (#284)."""

import pytest

from tests.integration.conftest import recusar_redis_de_fora, redis_url  # noqa: F401 (fixture)


@pytest.mark.parametrize(
    "url",
    [
        "redis://redis.exemplo.com:6379/0",
        "rediss://usuario:segredo@redis.exemplo.com:6380",
        "redis://10.0.0.5:6379/9",
        "redis://localhost.exemplo.com:6379/0",
        "redis://localhost:6379@redis.exemplo.com/0",
        "redis:///0?host=redis.exemplo.com",
    ],
)
def test_recusa_um_redis_de_outra_maquina_sem_repetir_a_url(url: str) -> None:
    with pytest.raises(pytest.fail.Exception, match="TEST_REDIS_URL não é desta máquina") as recusa:
        recusar_redis_de_fora(url)
    assert [x for x in ("exemplo", "segredo", "10.0.0.5") if x in str(recusa.value)] == []


@pytest.mark.parametrize(
    "url",
    [
        "redis://localhost:6379/0",
        "redis://127.0.0.1:32796/9",
        "redis://[::1]:6379",
        "redis://usuario:segredo@localhost:6379/0?client_name=outro_teste",
    ],
)
def test_aceita_um_redis_desta_maquina(url: str) -> None:
    recusar_redis_de_fora(url)


def test_a_fixture_se_recusa_a_rodar(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    monkeypatch.setenv("TEST_REDIS_URL", "redis://redis.exemplo.com:6379/0")
    with pytest.raises(pytest.fail.Exception, match="não é desta máquina"):
        request.getfixturevalue("redis_url")
