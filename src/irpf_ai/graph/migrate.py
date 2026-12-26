"""CLI das migrações de schema do Neo4j.

    uv run python -m irpf_ai.graph.migrate            # aplica as pendentes
    uv run python -m irpf_ai.graph.migrate --status   # só lista

No Railway roda como pre-deploy da `api`. Sai com código != 0 em falha.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from irpf_ai.core.config import get_settings
from irpf_ai.core.logging import configure_logging, get_logger
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import MigrationContext, apply_migrations, migration_status

log = get_logger(__name__)


async def _run(*, status_only: bool) -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.use_json_logs)
    client = GraphClient.from_settings(settings)
    ctx = MigrationContext.from_settings(settings)
    try:
        if status_only:
            for status in await migration_status(client, ctx):
                log.info(
                    "migracao", version=status.version, name=status.name, aplicada=status.applied
                )
        else:
            await apply_migrations(client, ctx)
    finally:
        await client.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrações de schema do Neo4j")
    parser.add_argument("--status", action="store_true", help="só lista o estado")
    args = parser.parse_args(argv)
    try:
        asyncio.run(_run(status_only=args.status))
    except Exception:
        log.exception("migracoes_falharam")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
