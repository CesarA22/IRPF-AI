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
from irpf_ai.cache.client import create_redis
from irpf_ai.core.config import Settings, get_settings
from irpf_ai.core.logging import configure_logging, get_logger
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import MigrationContext, apply_migrations

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    log.info("app_start", env=settings.app_env, version=__version__, commit=settings.git_commit)
    # Pools são criados uma vez e reaproveitados (o driver só conecta no primeiro uso).
    graph = GraphClient.from_settings(settings)
    app.state.graph = graph
    app.state.redis = create_redis(settings)
    app.state.db = create_db_engine(settings)
    if settings.neo4j_migrate_on_startup:
        await _migrate_best_effort(graph, settings)
    try:
        yield
    finally:
        await graph.close()
        await app.state.redis.aclose()
        await app.state.db.dispose()
        log.info("app_stop")


async def _migrate_best_effort(graph: GraphClient, settings: Settings) -> None:
    # Não derruba a API: o /health segue vivo e o erro fica no log (o CLI é o caminho principal).
    try:
        await apply_migrations(graph, MigrationContext.from_settings(settings))
    except Exception:
        log.exception("migracoes_no_startup_falharam")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(
        level=settings.log_level,
        json_logs=settings.use_json_logs,
        raise_exceptions=settings.app_env == "test",
    )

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
