import pytest
from pydantic import ValidationError

from irpf_ai.core.config import Settings
from tests.conftest import TEST_ENV

REQUIRED = [
    "NEO4J_URI",
    "NEO4J_USERNAME",
    "NEO4J_PASSWORD",
    "REDIS_URL",
    "DATABASE_URL",
    "PSEUDONIMO_KEY",
]


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key.upper(), str(value))
    return monkeypatch


def test_carrega_do_ambiente(env: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.neo4j_uri == "bolt://localhost:7687"
    assert settings.neo4j_database == "neo4j"
    assert settings.openai_embedding_dimensions == 1536
    assert settings.openai_api_key is None


@pytest.mark.parametrize("missing", REQUIRED)
def test_falha_rapido_sem_variavel_obrigatoria(env: pytest.MonkeyPatch, missing: str) -> None:
    env.delenv(missing)
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert missing.lower() in str(exc_info.value)


def test_segredos_nao_aparecem_em_repr_nem_em_erro(env: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "senha-de-teste" not in repr(settings)

    env.setenv("DATABASE_URL", "mysql://irpf:segredo-que-nao-pode-vazar@db/irpf")
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert "segredo-que-nao-pode-vazar" not in str(exc_info.value)


def test_pseudonimo_key_curta_e_rejeitada(env: pytest.MonkeyPatch) -> None:
    env.setenv("PSEUDONIMO_KEY", "curta")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@h:5432/db",
        "postgres://u:p@h:5432/db",
        "postgresql+asyncpg://u:p@h:5432/db",
    ],
)
def test_database_url_async_usa_asyncpg(env: pytest.MonkeyPatch, url: str) -> None:
    env.setenv("DATABASE_URL", url)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.database_url_async == "postgresql+asyncpg://u:p@h:5432/db"


def test_commit_vem_do_railway(env: pytest.MonkeyPatch) -> None:
    env.setenv("RAILWAY_GIT_COMMIT_SHA", "abc123")
    assert Settings(_env_file=None).git_commit == "abc123"  # type: ignore[call-arg]


@pytest.mark.parametrize(("app_env", "expected"), [("local", False), ("development", True)])
def test_logs_json_fora_do_local(env: pytest.MonkeyPatch, app_env: str, expected: bool) -> None:
    env.setenv("APP_ENV", app_env)
    env.delenv("LOG_JSON")
    assert Settings(_env_file=None).use_json_logs is expected  # type: ignore[call-arg]
