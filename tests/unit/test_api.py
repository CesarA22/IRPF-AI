import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from irpf_ai import __version__
from irpf_ai.api.app import create_app
from irpf_ai.core.config import Settings
from tests.conftest import liberar_sessao


def test_health(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "version": __version__,
        "commit": "unknown",
        "env": "test",
    }


def test_gera_request_id(client: TestClient) -> None:
    response = client.get("/health")
    assert len(response.headers["X-Request-ID"]) == 32


def test_propaga_request_id_valido(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "n8n-run-42"})
    assert response.headers["X-Request-ID"] == "n8n-run-42"


def test_descarta_request_id_invalido(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "x\ny" * 40})
    assert response.headers["X-Request-ID"] != "x\ny" * 40
    assert len(response.headers["X-Request-ID"]) == 32


def test_openapi_so_com_sessao(client: TestClient) -> None:
    assert client.get("/openapi.json").status_code == 401  # o schema não é público

    liberar_sessao(client.app)  # type: ignore[arg-type]
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert "/health" in response.json()["paths"]


def test_404_padronizado(client: TestClient) -> None:
    response = client.get("/nao-existe")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["X-Request-ID"]


class _Payload(BaseModel):
    cpf: str
    valor: int


@pytest.fixture
def app_com_rotas_de_teste(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/boom")
    async def boom() -> None:
        msg = "detalhe interno que não pode vazar"
        raise RuntimeError(msg)

    @app.post("/eco")
    async def eco(payload: _Payload) -> _Payload:
        return payload

    return app


def test_500_sem_stack_trace(app_com_rotas_de_teste: FastAPI) -> None:
    with TestClient(app_com_rotas_de_teste) as client:
        response = client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "Erro interno.",
            "request_id": response.headers["X-Request-ID"],
        }
    }
    assert "detalhe interno" not in response.text


def test_422_nao_ecoa_o_valor_enviado(app_com_rotas_de_teste: FastAPI) -> None:
    with TestClient(app_com_rotas_de_teste) as client:
        response = client.post("/eco", json={"cpf": "52998224725", "valor": "não é número"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["loc"] == ["body", "valor"]
    assert "52998224725" not in response.text
    assert "não é número" not in response.text


def test_log_de_acesso_em_json_com_request_id(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/health", headers={"X-Request-ID": "req-1"})

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    access = [e for e in events if e["event"] == "http_request"]
    assert access == [
        {
            "event": "http_request",
            "request_id": "req-1",
            "method": "GET",
            "route": "/health",
            "status": 200,
            "duration_ms": access[0]["duration_ms"],
            "interrupted": False,
            "logger": "irpf_ai.api.middleware",
            "level": "info",
            "timestamp": access[0]["timestamp"],
        }
    ]
    assert response.status_code == 200
