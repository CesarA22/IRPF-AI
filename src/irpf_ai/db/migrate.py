"""CLI das migrações do Postgres (Alembic), no mesmo molde das do grafo.

    uv run python -m irpf_ai.db.migrate            # aplica as pendentes (upgrade head)
    uv run python -m irpf_ai.db.migrate --status   # só lê: revisão atual e a mais nova

As revisões moram no pacote (`irpf_ai/db/migrations`), para chegarem à imagem de runtime. A
URL vai por `config.attributes`, nunca por arquivo (a senha não passa por `ConfigParser`).
No Railway roda como pre-deploy da `api`. Sai com código != 0 em falha.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from irpf_ai.core.config import Settings, get_settings
from irpf_ai.core.logging import configure_logging, get_logger

log = get_logger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(settings: Settings) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["sqlalchemy_url"] = settings.database_url_async
    config.attributes["connect_timeout_s"] = settings.postgres_connect_timeout_s
    return config


def upgrade(settings: Settings) -> None:
    command.upgrade(alembic_config(settings), "head")


def head_revision(settings: Settings) -> str | None:
    return ScriptDirectory.from_config(alembic_config(settings)).get_current_head()


async def current_revision(settings: Settings) -> str | None:
    """Revisão aplicada no banco, só lendo (None se nada foi aplicado)."""
    engine = create_async_engine(
        settings.database_url_async,
        connect_args={"timeout": settings.postgres_connect_timeout_s},
    )
    try:
        async with engine.connect() as conn:
            tem_tabela = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).has_table("alembic_version")
            )
            if not tem_tabela:
                return None
            return (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrações do Postgres (Alembic)")
    parser.add_argument("--status", action="store_true", help="só lê o estado")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.use_json_logs)
    try:
        if args.status:
            atual = asyncio.run(current_revision(settings))
            log.info("postgres_migracao", atual=atual, mais_nova=head_revision(settings))
        else:
            upgrade(settings)
            log.info("postgres_migracoes_ok", revisao=head_revision(settings))
    except Exception:
        log.exception("postgres_migracoes_falharam")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
