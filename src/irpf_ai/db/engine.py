"""Engine SQLAlchemy async (asyncpg): um pool por processo, com timeouts explícitos."""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from irpf_ai.core.config import Settings


def create_db_engine(settings: Settings) -> AsyncEngine:
    """Cria o engine (o pool só conecta no primeiro uso). Feche com `await dispose()`."""
    return create_async_engine(
        settings.database_url_async,
        pool_size=settings.postgres_pool_size,
        max_overflow=settings.postgres_max_overflow,
        pool_timeout=settings.postgres_connect_timeout_s,
        # Conexões ociosas são testadas antes do uso (o proxy do Railway derruba ociosas).
        pool_pre_ping=True,
        connect_args={
            "timeout": settings.postgres_connect_timeout_s,
            "command_timeout": settings.postgres_command_timeout_s,
        },
    )
