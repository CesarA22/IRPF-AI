"""Registro das medições do holdout (#92): só nos marcos, no máximo uma vez por PR.

O registro (``conjuntos/holdout_medicoes.yaml``) é versionado e só tem números agregados.
Cada ``--holdout-marco`` acrescenta uma medição; o relatório mostra quantas já houve e, sem
medição na execução, o resultado do último marco.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml

REGISTRO = Path(__file__).with_name("conjuntos") / "holdout_medicoes.yaml"
_CABECALHO_PADRAO = "# Registro das medições do holdout do Classificador (#92).\n"


@dataclass(frozen=True)
class Medicao:
    n: int
    quando: str
    contexto: str
    estrito: str
    cobertura: str
    tipo: str
    erradas: int | None
    abstencoes: int | None


def carregar(caminho: Path = REGISTRO) -> list[Medicao]:
    if not caminho.is_file():
        return []
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
    return [Medicao(**m) for m in dados.get("medicoes") or []]


def _cabecalho(caminho: Path) -> str:
    if not caminho.is_file():
        return _CABECALHO_PADRAO
    linhas = caminho.read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(linha for linha in linhas if linha.startswith("#")) or _CABECALHO_PADRAO


def registrar(
    contexto: str,
    *,
    estrito: str,
    cobertura: str,
    tipo: str,
    erradas: int,
    abstencoes: int,
    caminho: Path = REGISTRO,
    agora: datetime | None = None,
) -> Medicao:
    """Acrescenta a medição ao registro, preservando o cabeçalho de comentários."""
    anteriores = carregar(caminho)
    quando = (agora or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%MZ")
    nova = Medicao(
        len(anteriores) + 1, quando, contexto, estrito, cobertura, tipo, erradas, abstencoes
    )
    corpo = yaml.safe_dump(
        {"medicoes": [asdict(m) for m in (*anteriores, nova)]},
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=None,
        width=200,
    )
    caminho.write_text(_cabecalho(caminho) + corpo, encoding="utf-8", newline="\n")
    return nova


def linha_da_contagem(medicoes: Sequence[Medicao], *, medido_agora: bool) -> str:
    total = len(medicoes)
    if medido_agora:
        return (
            f"Holdout medido {total} vezes desde o congelamento; esta é a medição {total},"
            " registrada em `conjuntos/holdout_medicoes.yaml`."
        )
    return (
        f"Holdout medido {total} vezes desde o congelamento; NÃO medido nesta execução (só nos"
        " marcos, com `--holdout-marco`)."
    )
