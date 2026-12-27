"""Engine SQLAlchemy async (asyncpg): um pool por processo, com timeouts explícitos."""

import sqlalchemy.exc
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from irpf_ai.core.config import Settings

# O pool não entregou conexão em `postgres_connect_timeout_s`: falta de capacidade, que passa.
SemConexaoError = sqlalchemy.exc.TimeoutError
_CONEXOES = "conexoes_do_pool"


def create_db_engine(settings: Settings) -> AsyncEngine:
    """Cria o engine (o pool só conecta no primeiro uso). Feche com `await dispose()`."""
    return create_async_engine(
        settings.database_url_async,
        pool_size=settings.postgres_pool_size,
        max_overflow=settings.postgres_max_overflow,
        pool_timeout=settings.postgres_connect_timeout_s,
        # Conexões ociosas são testadas antes do uso (o proxy do Railway derruba ociosas).
        pool_pre_ping=True,
        connect_args=settings.postgres_connect_args,
        # Lido por `conexoes`: o SQLAlchemy não expõe o overflow máximo do pool.
        execution_options={_CONEXOES: settings.postgres_pool_size + settings.postgres_max_overflow},
    )


def conexoes(engine: AsyncEngine) -> int:
    """Quantas conexões o pool deste engine (de `create_db_engine`) pode abrir ao todo."""
    return int(engine.get_execution_options()[_CONEXOES])
