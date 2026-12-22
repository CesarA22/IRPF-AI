"""Todas as migrações, na ordem: Neo4j (schema do grafo) e Postgres (Alembic).

    python -m irpf_ai.migrate            # aplica as pendentes
    python -m irpf_ai.migrate --status   # só lê

É o pre-deploy da `api` no Railway. Para na primeira falha, com código != 0: o deploy falha
e a versão anterior segue no ar.
"""

import sys
from collections.abc import Callable, Sequence

from irpf_ai.db import migrate as postgres
from irpf_ai.graph import migrate as grafo

Etapa = Callable[[Sequence[str] | None], int]
ETAPAS: tuple[Etapa, ...] = (grafo.main, postgres.main)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    for etapa in ETAPAS:
        if (codigo := etapa(args)) != 0:
            return codigo
    return 0


if __name__ == "__main__":
    sys.exit(main())
