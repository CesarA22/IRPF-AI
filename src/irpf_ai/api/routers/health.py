from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from irpf_ai import __version__
from irpf_ai.api.deps import get_app_settings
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
