"""Gera os conjuntos congelados do Classificador (#92). Roda uma vez; o JSON vai para o git.

```bash
# conjunto original do #111: gerador, cenários e gabarito do commit do merge, com os membros
# do dossiê acrescentados (o titular é o {token}); nada mais muda
uv run python -m evals.classificador.congelar original
# holdout: cenários escritos à parte, sem acesso às regras, gerados com semente própria
uv run python -m evals.classificador.congelar holdout --cenarios <yaml> --semente 20270110
```

Regerar um conjunto congelado é uma mudança de gabarito: commit próprio, com justificativa.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from evals.classificador import conjuntos, sinteticos

COMMIT_PR111 = "b735838"  # squash do #111 em dev
SEMENTE_PR111 = 7


def _modulo_antigo(pasta: Path) -> Any:
    git = shutil.which("git")
    if git is None:
        raise SystemExit("git não encontrado")
    for nome in ("sinteticos.py", "cenarios.yaml"):
        conteudo = subprocess.run(  # noqa: S603  (argumentos fixos: commit e caminho)
            [git, "show", f"{COMMIT_PR111}:evals/classificador/{nome}"],
            check=True,
            capture_output=True,
        ).stdout
        (pasta / nome).write_bytes(conteudo)
    spec = importlib.util.spec_from_file_location("sinteticos_pr111", pasta / "sinteticos.py")
    if spec is None or spec.loader is None:
        raise SystemExit("gerador do #111 não carregou")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo  # dataclasses resolvem anotações pelo módulo registrado
    spec.loader.exec_module(modulo)
    return modulo


def original() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        antigo = _modulo_antigo(Path(tmp))
        casos = antigo.gerar(antigo.carregar(), semente=SEMENTE_PR111)
    com_membros = []
    for c in casos:
        # o mesmo token que o gerador do #111 pôs no lugar de {token}
        titular = hashlib.sha256(f"{SEMENTE_PR111}:{c.cenario.id}".encode()).hexdigest()
        doc = dataclasses.replace(c.doc, membros=frozenset({titular}))
        com_membros.append(dataclasses.replace(c, doc=doc))
    conjuntos.congelar(
        com_membros,
        conjuntos.ORIGINAL,
        conjunto="original-pr111",
        origem=f"gerador e cenários de {COMMIT_PR111}, semente {SEMENTE_PR111}, + membros",
    )


def holdout(cenarios: Path, semente: int) -> None:
    casos = sinteticos.gerar(sinteticos.carregar(cenarios), semente=semente)
    conjuntos.congelar(
        casos,
        conjuntos.HOLDOUT,
        conjunto="holdout",
        origem=f"cenários escritos sem acesso às regras, semente {semente}",
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.classificador.congelar")
    sub = p.add_subparsers(dest="conjunto", required=True)
    sub.add_parser("original")
    h = sub.add_parser("holdout")
    h.add_argument("--cenarios", type=Path, required=True)
    h.add_argument("--semente", type=int, required=True)
    args = p.parse_args(argv)
    if args.conjunto == "original":
        original()
    else:
        holdout(args.cenarios, args.semente)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
