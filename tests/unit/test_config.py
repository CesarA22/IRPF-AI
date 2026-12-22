from pathlib import Path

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
    env.setenv("APP_USER", "usuario")
    env.setenv("APP_PASSWORD", "senha-de-teste")
    env.delenv("LOG_JSON")
    assert Settings(_env_file=None).use_json_logs is expected  # type: ignore[call-arg]


@pytest.mark.parametrize("app_env", ["development", "staging", "production"])
@pytest.mark.parametrize(("usuario", "senha"), [(None, "x"), ("u", None), ("u", "")])
def test_acesso_obrigatorio_nos_ambientes_do_railway(
    env: pytest.MonkeyPatch, app_env: str, usuario: str | None, senha: str | None
) -> None:
    env.setenv("APP_ENV", app_env)
    for nome, valor in (("APP_USER", usuario), ("APP_PASSWORD", senha)):
        if valor is None:
            env.delenv(nome, raising=False)
        else:
            env.setenv(nome, valor)
    with pytest.raises(ValidationError, match="APP_USER e APP_PASSWORD"):
        Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("missing", REQUIRED)
@pytest.mark.parametrize("blank", ["", "   "])
def test_obrigatoria_vazia_e_rejeitada(env: pytest.MonkeyPatch, missing: str, blank: str) -> None:
    env.setenv(missing, blank)
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert missing.lower() in str(exc_info.value)


@pytest.mark.parametrize(
    "optional",
    ["OPENAI_API_KEY", "OPENAI_MODEL_FAST", "PLAYGROUND_PASSWORD", "KNOWLEDGE_DIR", "LOG_JSON"],
)
def test_opcional_vazia_vira_none(env: pytest.MonkeyPatch, optional: str) -> None:
    env.setenv(optional, "")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert getattr(settings, optional.lower()) is None


def test_dotenv_com_vazios_conta_como_ausente(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for key in TEST_ENV:
        monkeypatch.delenv(key.upper(), raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "\n".join(f"{key.upper()}={value}" for key, value in TEST_ENV.items())
        + "\nNEO4J_PASSWORD=\nKNOWLEDGE_DIR=\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=dotenv)  # type: ignore[call-arg]
    assert "neo4j_password" in str(exc_info.value)


ENV_EXAMPLE = Path(__file__).parents[2] / ".env.example"


def test_env_example_compativel_com_docker_env_file() -> None:
    # `docker run --env-file` não entende comentário no fim da linha.
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            assert key.isupper(), line
            assert "#" not in value, line


def test_env_example_carrega_com_segredos_preenchidos(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in TEST_ENV:
        monkeypatch.delenv(key.upper(), raising=False)
    monkeypatch.setenv("NEO4J_PASSWORD", "senha-de-teste")
    monkeypatch.setenv("PSEUDONIMO_KEY", "chave-de-teste-com-pelo-menos-32-caracteres")
    settings = Settings(_env_file=ENV_EXAMPLE)  # type: ignore[call-arg]
    assert settings.app_env == "local"
    assert settings.knowledge_dir is None
    assert settings.openai_api_key is None


def test_prazo_do_agente_precisa_caber_no_timeout_do_chat(settings: Settings) -> None:
    dados = settings.model_dump() | {"agent_deadline_s": 10.0, "chat_timeout_s": 10.0}
    with pytest.raises(ValidationError, match="AGENT_DEADLINE_S"):
        Settings(_env_file=None, **dados)  # type: ignore[arg-type]
