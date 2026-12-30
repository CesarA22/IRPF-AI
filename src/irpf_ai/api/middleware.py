"""Middleware ASGI puro (compatível com streaming/SSE) de contexto da requisição.

- Aceita `X-Request-ID` só se for seguro (sem cara de CPF/CNPJ); senão gera um UUID.
  Devolve no header e liga ao contexto do structlog.
- Registra uma linha de acesso por requisição (rota-modelo, status, duração, interrupção).
- Respostas de `/v1/sessao` (caminho exato) saem com `Cache-Control: no-store`, inclusive os
  erros: o corpo do login e o da sessão atual trazem o csrf_token (#95).
- Exceção não tratada: loga só tipo e local no código. Antes do início da resposta, responde
  500 padronizado; depois do início, avisa o servidor com `ResponseInterruptedError` para ele
  abortar a conexão (o cliente não pode achar que recebeu a resposta inteira).
"""

import asyncio
import re
import time
import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from irpf_ai.api.errors import error_response
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import parece_documento

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_UNMATCHED_ROUTE = "<sem rota>"
# Caminhos cujas respostas nunca vão para cache (navegador, proxy ou CDN), em qualquer status.
SEM_CACHE = frozenset({"/v1/sessao", "/v1/sessao/senha"})

log = get_logger(__name__)


class ResponseInterruptedError(Exception):
    """A aplicação falhou depois de começar a enviar a resposta."""


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", ()):
        if name == b"x-request-id":
            candidate = bytes(value).decode("latin-1")
            # 11+ dígitos (CPF, CNPJ, telefone...), com ou sem separadores: descarta.
            if _VALID_REQUEST_ID.fullmatch(candidate) and not parece_documento(candidate):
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
        caminho = scope.get("path", "")
        # A gestão das contas também: a resposta da criação e da redefinição traz a temporária.
        sem_cache = caminho in SEM_CACHE or caminho.startswith("/v1/admin/")
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status_code = 500
        response_started = False
        interrupted = False
        start = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers.append(REQUEST_ID_HEADER, request_id)
                if sem_cache:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except asyncio.CancelledError:
            interrupted = True  # cliente desconectou ou servidor encerrando
            raise
        except Exception as exc:
            route = _route_template(scope)
            if not response_started:
                # exc_info passa por safe_exception_info: só tipo e frames, sem mensagem/locais.
                log.error("erro_nao_tratado", route=route, exc_info=exc)
                response = error_response(500, "Erro interno.", request_id=request_id)
                await response(scope, receive, send_with_request_id)
            else:
                interrupted = True
                log.error("resposta_interrompida", route=route, exc_info=exc)
                # Sem encadear a original: o servidor loga só este tipo, sem mensagem.
                raise ResponseInterruptedError from None
        finally:
            log.info(
                "http_request",
                method=scope["method"],
                route=_route_template(scope),
                status=status_code,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
                interrupted=interrupted,
            )
            structlog.contextvars.clear_contextvars()
