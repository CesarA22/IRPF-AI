"""Formato único de erro da API: `{"error": {"code", "message", "request_id", "details"}}`.

Nunca devolvemos stack trace nem o valor enviado pelo cliente (pode conter PII).
"""

from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from irpf_ai.core.security import mascarar_pii

_CODES_BY_STATUS = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    422: "validation_error",
    429: "too_many_requests",
    500: "internal_error",
    501: "not_implemented",
    503: "service_unavailable",
}


EXTRA_FIELD = "<campo_extra>"


class ApiError(StarletteHTTPException):
    """Erro com código estável no contrato (o cliente reage pelo `code`, não pelo status)."""

    def __init__(
        self, status_code: int, code: str, message: str, *, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(status_code=status_code, detail=message, headers=headers)
        self.code = code


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: list[dict[str, Any]] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


def request_id_of(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else None


def error_response(
    status_code: int,
    message: str,
    *,
    request_id: str | None,
    code: str | None = None,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorDetail(
            code=code or _CODES_BY_STATUS.get(status_code, f"http_{status_code}"),
            message=message,
            request_id=request_id,
            details=details,
        )
    )
    return JSONResponse(
        body.model_dump(exclude_none=True), status_code=status_code, headers=headers
    )


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101  # contrato do Starlette
    message = exc.detail if isinstance(exc.detail, str) else "Erro na requisição."
    return error_response(
        exc.status_code,
        message,
        code=exc.code if isinstance(exc, ApiError) else None,
        request_id=request_id_of(request),
        headers=getattr(exc, "headers", None),
    )


def _safe_loc(err: Mapping[str, Any]) -> list[str | int]:
    """Localização do erro sem nada que o cliente escolheu.

    Em `extra_forbidden`, o último componente é o nome da chave enviada (pode ser um CPF):
    vira `<campo_extra>`. Os demais componentes de texto passam pelo mascaramento de PII
    (chaves de mapas também vêm do cliente).
    """
    loc: list[str | int] = list(err.get("loc", ()))
    if err.get("type") == "extra_forbidden" and loc:
        loc[-1] = EXTRA_FIELD
    return [mascarar_pii(parte) if isinstance(parte, str) else parte for parte in loc]


async def _validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101  # contrato do FastAPI
    # Sem `input`/`ctx`: o valor enviado pode conter CPF ou outro dado pessoal.
    details = [
        {"loc": _safe_loc(err), "msg": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    return error_response(
        422, "Requisição inválida.", request_id=request_id_of(request), details=details
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)


def nao_implementado(issue: int) -> ApiError:
    """Rota do contrato publicado (ADR 0015) cuja implementação ainda não entrou."""
    return ApiError(
        501, "nao_implementado", f"Contrato publicado; a implementação vem na issue #{issue}."
    )


NAO_IMPLEMENTADO: dict[int | str, dict[str, Any]] = {
    501: {
        "model": ErrorResponse,
        "description": "nao_implementado: contrato publicado (ADR 0015), implementação pendente.",
    }
}
