from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from irpf_ai import __version__
from irpf_ai.api.deps import get_app_settings, get_ready_checks
from irpf_ai.api.readiness import Check, CheckResult, run_checks
from irpf_ai.core.config import Settings

router = APIRouter(tags=["saúde"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    commit: str
    env: str


@router.get("/health", summary="Processo vivo (liveness)")
async def health(settings: Annotated[Settings, Depends(get_app_settings)]) -> HealthResponse:
    """Não toca em dependências externas: serve de healthcheck do Railway."""
    return HealthResponse(
        status="ok", version=__version__, commit=settings.git_commit, env=settings.app_env
    )


class ReadyResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, CheckResult]


@router.get(
    "/ready",
    summary="Dependências prontas (readiness)",
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse, "description": "Alguma dependência falhou."}},
)
async def ready(
    checks: Annotated[dict[str, Check], Depends(get_ready_checks)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> JSONResponse:
    """Neo4j (`RETURN 1` em leitura), Redis (`PING`) e Postgres (`SELECT 1`), em paralelo.

    Não é o healthcheck do Railway (esse é o `/health`): um banco lento não derruba a API.
    """
    resultado = await run_checks(checks, settings.ready_timeout_s)
    pronto = all(valor == "ok" for valor in resultado.values())
    body = ReadyResponse(status="ok" if pronto else "unavailable", checks=resultado)
    return JSONResponse(body.model_dump(), status_code=200 if pronto else 503)
