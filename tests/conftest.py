import logging
import os
from collections.abc import Iterator

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from irpf_ai.api.app import create_app
from irpf_ai.api.session import Sessao, exigir_sessao, exigir_sessao_com_csrf
from irpf_ai.core.config import Settings
from tests.servicos_de_teste import mensagem_de_recusa, servicos_de_fora


def pytest_configure(config: pytest.Config) -> None:
    """Antes de coletar e de rodar qualquer teste: as `TEST_*` só podem apontar para esta máquina,
    porque os testes de integração gravam e apagam dados nelas (#289)."""
    if nomes := servicos_de_fora(os.environ):
        pytest.exit(mensagem_de_recusa(nomes), returncode=pytest.ExitCode.USAGE_ERROR)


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
    # Nem cria o admin do ambiente no banco de teste.
    "app_user": None,
    "app_password": None,
    "ano_calendario_padrao": 2025,
}


@pytest.fixture(autouse=True)
def _logging_isolado() -> Iterator[None]:
    """O logging é global no processo (structlog e logger raiz), e a app e os CLIs o configuram:
    o que um teste muda é desfeito no fim dele, para não depender da ordem dos arquivos (#223)."""
    config = structlog.get_config()
    raiz = logging.getLogger()
    handlers, nivel, mostra_erros = list(raiz.handlers), raiz.level, logging.raiseExceptions
    yield
    structlog.configure(**config)
    raiz.handlers[:] = handlers
    raiz.setLevel(nivel)
    logging.raiseExceptions = mostra_erros


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, **TEST_ENV)  # type: ignore[arg-type]


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


SESSAO_DE_TESTE = Sessao(
    usuario="teste",
    csrf_token="csrf-de-teste",
    token="token-de-teste",
    conta_id="0f1e2d3c4b5a69788796a5b4c3d2e1f0",
    nome="Teste",
    papel="admin",
)


def liberar_sessao(app: FastAPI) -> FastAPI:
    """Para testes que não são da sessão: toda rota protegida recebe uma sessão válida."""
    app.dependency_overrides[exigir_sessao] = lambda: SESSAO_DE_TESTE
    app.dependency_overrides[exigir_sessao_com_csrf] = lambda: SESSAO_DE_TESTE
    return app
