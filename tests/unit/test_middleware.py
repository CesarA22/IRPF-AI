"""Middleware de contexto e logging: nada de PII nem detalhe de exceção nos logs."""

import json
import logging
from collections.abc import AsyncIterator

import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.types import Message, Receive, Scope, Send

from irpf_ai.api.app import create_app
from irpf_ai.api.middleware import RequestContextMiddleware, ResponseInterruptedError
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import configure_logging

MARCADORES = ("MARCADOR-MSG", "MARCADOR-LOCAL", "MARCADOR-PATH", "MARCADOR-BODY")


def _events(out: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]


class _Payload(BaseModel):
    cpf: str


@pytest.mark.parametrize("json_logs", [True, False])
def test_erro_nao_vaza_mensagem_locais_path_nem_body(
    settings: Settings, capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    app = create_app(settings.model_copy(update={"log_json": json_logs}))

    @app.post("/boom/{marcador}")
    async def boom(marcador: str, payload: _Payload) -> None:
        segredo_local = "MARCADOR-LOCAL"
        msg = f"falhou: MARCADOR-MSG {marcador} {payload.cpf} {segredo_local}"
        raise RuntimeError(msg)

    with TestClient(app) as client:
        response = client.post("/boom/MARCADOR-PATH", json={"cpf": "MARCADOR-BODY"})

    out = capsys.readouterr().out
    assert response.status_code == 500
    for marcador in MARCADORES:
        assert marcador not in out
        assert marcador not in response.text
    assert "erro_nao_tratado" in out
    assert "builtins.RuntimeError" in out
    assert "/boom/{marcador}" in out


def test_excecao_em_log_da_stdlib_tambem_e_sanitizada(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(json_logs=True)
    try:
        segredo_local = "MARCADOR-LOCAL"
        raise ValueError("MARCADOR-MSG " + segredo_local)
    except ValueError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")

    out = capsys.readouterr().out
    assert "MARCADOR" not in out
    (event,) = _events(out)
    assert event["error_type"] == "builtins.ValueError"
    assert event["error_frames"]
    assert "exception" not in event


@pytest.mark.parametrize("request_id", ["52998224725", "529.982.247-25", "req-52998224725"])
def test_request_id_com_cara_de_cpf_e_descartado(
    settings: Settings, capsys: pytest.CaptureFixture[str], request_id: str
) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/health", headers={"X-Request-ID": request_id})

    assert response.headers["X-Request-ID"] != request_id
    assert len(response.headers["X-Request-ID"]) == 32
    out = capsys.readouterr().out
    assert "52998224725" not in out
    assert "529.982.247-25" not in out


def _scope() -> Scope:
    return {"type": "http", "method": "GET", "path": "/sse", "headers": []}


async def _receive() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


async def test_falha_apos_inicio_da_resposta_avisa_o_servidor(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(json_logs=True)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"data: 1\n\n", "more_body": True})
        segredo_local = "MARCADOR-LOCAL"
        raise RuntimeError("MARCADOR-MSG " + segredo_local)

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    with pytest.raises(ResponseInterruptedError) as exc_info:
        await RequestContextMiddleware(app)(_scope(), _receive, send)

    assert exc_info.value.__cause__ is None
    # Nenhum segundo http.response.start nem fim "limpo" da resposta.
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[-1]["more_body"] is True

    out = capsys.readouterr().out
    assert "MARCADOR" not in out
    events = {e["event"]: e for e in _events(out)}
    assert events["resposta_interrompida"]["error_type"] == "builtins.RuntimeError"
    assert events["http_request"]["status"] == 200
    assert events["http_request"]["interrupted"] is True


def test_falha_no_meio_de_streaming_pela_app(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/sse")
    async def sse() -> StreamingResponse:
        async def eventos() -> AsyncIterator[str]:
            yield "event: token\ndata: oi\n\n"
            raise RuntimeError("MARCADOR-MSG")

        return StreamingResponse(eventos(), media_type="text/event-stream")

    with TestClient(app) as client, pytest.raises(ResponseInterruptedError):
        client.get("/sse")
