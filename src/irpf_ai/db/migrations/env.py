"""Ambiente do Alembic (async). A URL vem de `config.attributes`, nunca de arquivo."""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from irpf_ai.db.models import metadata

config = context.config


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    engine = create_async_engine(
        config.attributes["sqlalchemy_url"],
        connect_args={"timeout": config.attributes.get("connect_timeout_s", 10)},
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    msg = "migrações só rodam online (python -m irpf_ai.db.migrate)"
    raise RuntimeError(msg)
asyncio.run(_online())
