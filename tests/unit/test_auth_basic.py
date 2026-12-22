"""Acesso por HTTP Basic: tudo fechado, menos /health, /ready e o /playground."""

import base64
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoMemory
from irpf_ai.api.deps import get_ready_checks
from irpf_ai.core.config import Settings

USUARIO, SENHA = "escritorio", "senha-forte-de-teste"


def _basic(usuario: str, senha: str) -> dict[str, str]:
    token = base64.b64encode(f"{usuario}:{senha}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


async def _ok() -> None:
    return None


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    config = settings.model_copy(update={"app_user": USUARIO, "app_password": SecretStr(SENHA)})
    app = create_app(config, answer_agent=StubAnswerAgent(), chat_memory=NoMemory())
    app.dependency_overrides[get_ready_checks] = lambda: {"neo4j": _ok}
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("metodo", "caminho"),
    [
        ("post", "/v1/chat"),
        ("get", "/docs"),
        ("get", "/openapi.json"),
        ("get", "/redoc"),
        ("get", "/v1/rota-que-ainda-nao-existe"),
    ],
)
def test_sem_credencial_e_401_com_www_authenticate(
    client: TestClient, metodo: str, caminho: str
) -> None:
    response = client.request(metodo, caminho, json={"question": "oi"})

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Basic")
    assert response.json()["error"]["code"] == "unauthorized"
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


@pytest.mark.parametrize(
    "headers",
    [
        _basic(USUARIO, "errada"),
        _basic("outro", SENHA),
        {"Authorization": "Basic nao-e-base64!"},
        {"Authorization": "Bearer " + SENHA},
        {"Authorization": "Basic " + base64.b64encode(b"sem-dois-pontos").decode()},
    ],
)
def test_credencial_errada_ou_malformada_e_401_sem_eco(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.get("/docs", headers=headers)

    assert response.status_code == 401
    assert SENHA not in response.text
    assert USUARIO not in response.text


def test_com_credencial_tudo_funciona(client: TestClient) -> None:
    auth = _basic(USUARIO, SENHA)

    assert client.get("/docs", headers=auth).status_code == 200
    assert client.get("/openapi.json", headers=auth).status_code == 200
    chat = client.post("/v1/chat", json={"question": "oi"}, headers=auth)
    assert chat.status_code == 200
    assert chat.headers["content-type"].startswith("text/event-stream")


def test_health_e_ready_seguem_abertos(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200


def test_playground_nao_passa_por_este_basic(client: TestClient) -> None:
    # Sem PLAYGROUND_* o playground não é montado: a rota não existe (404), mas o pedido não
    # é barrado aqui (o /playground tem o próprio Basic quando montado).
    assert client.get("/playground/").status_code == 404


def test_sem_credenciais_em_local_ou_test_a_protecao_fica_desligada(settings: Settings) -> None:
    with TestClient(create_app(settings, chat_memory=NoMemory())) as client:
        assert client.get("/openapi.json").status_code == 200
