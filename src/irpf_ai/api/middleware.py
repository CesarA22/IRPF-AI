"""Middleware ASGI puro (compatível com streaming/SSE) de contexto da requisição.

- Gera ou aceita `X-Request-ID`, devolve no header e liga ao contexto do structlog.
- Registra uma linha de acesso por requisição (rota-modelo, status, duração).
- Captura exceção não tratada: loga com traceback e responde 500 padronizado, sem vazar detalhes.
"""

import re
import time
import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from irpf_ai.api.errors import error_response
from irpf_ai.core.logging import get_logger

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_UNMATCHED_ROUTE = "<sem rota>"

log = get_logger(__name__)


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", ()):
        if name == b"x-request-id":
            candidate = bytes(value).decode("latin-1")
            if _VALID_REQUEST_ID.fullmatch(candidate):
                return candidate
            return None
    return None


def _route_template(scope: Scope) -> str:
    # Rota-modelo (ex.: /v1/documents/{id}), nunca o path cru: evita PII e cardinalidade alta.
    path = getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) else _UNMATCHED_ROUTE


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status_code = 500
        response_started = False
        start = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message).append(REQUEST_ID_HEADER, request_id)
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            log.exception("erro_nao_tratado", route=_route_template(scope))
            if not response_started:
                response = error_response(500, "Erro interno.", request_id=request_id)
                await response(scope, receive, send_with_request_id)
        finally:
            log.info(
                "http_request",
                method=scope["method"],
                route=_route_template(scope),
                status=status_code,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
            )
            structlog.contextvars.clear_contextvars()
