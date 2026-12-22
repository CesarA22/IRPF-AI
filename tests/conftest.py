from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from irpf_ai.api.app import create_app
from irpf_ai.api.session import Sessao, exigir_sessao, exigir_sessao_com_csrf
from irpf_ai.core.config import Settings

# Valores falsos: nenhum segredo real em teste.
TEST_ENV = {
    "app_env": "test",
    "log_json": True,
    "neo4j_uri": "bolt://localhost:7687",
    "neo4j_username": "neo4j",
    "neo4j_password": "senha-de-teste",
    "redis_url": "redis://localhost:6379/0",
    "database_url": "postgresql://irpf:senha-de-teste@localhost:5432/irpf",
    "pseudonimo_key": "chave-de-teste-com-pelo-menos-32-caracteres",
    # Explícito para vencer o ambiente (ex.: `railway run pytest`): teste não chama a OpenAI.
    "openai_api_key": None,
}


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, **TEST_ENV)  # type: ignore[arg-type]


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


SESSAO_DE_TESTE = Sessao(usuario="teste", csrf_token="csrf-de-teste", token="token-de-teste")


def liberar_sessao(app: FastAPI) -> FastAPI:
    """Para testes que não são da sessão: toda rota protegida recebe uma sessão válida."""
    app.dependency_overrides[exigir_sessao] = lambda: SESSAO_DE_TESTE
    app.dependency_overrides[exigir_sessao_com_csrf] = lambda: SESSAO_DE_TESTE
    return app
