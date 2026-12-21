"""Fábrica da aplicação FastAPI.

Rodar: `uvicorn irpf_ai.api.app:create_app --factory`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from irpf_ai import __version__
from irpf_ai.api.errors import install_error_handlers
from irpf_ai.api.middleware import RequestContextMiddleware
from irpf_ai.api.routers import health
from irpf_ai.core.config import Settings, get_settings
from irpf_ai.core.logging import configure_logging, get_logger

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    # Pools (Neo4j, Redis, Postgres) são abertos aqui e fechados na saída (#4, #6).
    log.info("app_start", env=settings.app_env, version=__version__, commit=settings.git_commit)
    try:
        yield
    finally:
        log.info("app_stop")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.use_json_logs)

    app = FastAPI(
        title="IRPF-AI",
        version=__version__,
        description="API da PoC DIRPF (Choaib & Paiva / K&F).",
        lifespan=lifespan,
    )
    app.state.settings = settings

    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    # Routers de negócio entram sob o prefixo /v1 (ex.: documents, chat).
    return app
