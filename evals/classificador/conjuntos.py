"""Conjuntos CONGELADOS do Classificador (#92): o original do #111 e o holdout.

Regras do Maestro (22/12) para a integridade da métrica:
1. toda mudança de gabarito vai em commit próprio, com a justificativa caso a caso;
2. a meta de 90% é medida num HOLDOUT congelado, gerado com semente própria e nunca usado no
   desenvolvimento;
3. o relatório mostra sempre três números: o conjunto original do #111, o de desenvolvimento
   atual e o holdout.

Um conjunto congelado é um JSON com os documentos já gerados (páginas, membros, campos e
gabarito). Mudar o gerador ou os cenários de desenvolvimento não o altera. O holdout nunca é
listado caso a caso no relatório: quem desenvolve vê só os números agregados.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from evals.classificador.sinteticos import Caso, Cenario
from irpf_ai.agents.classificador.modelos import DocumentoParaClassificar, Valor

PASTA = Path(__file__).with_name("conjuntos")
ORIGINAL = PASTA / "original_pr111.json"
HOLDOUT = PASTA / "holdout.json"


def _valor_json(v: Valor) -> Any:
    if isinstance(v, Decimal):
        return {"decimal": str(v)}
    if isinstance(v, date):
        return {"data": v.isoformat()}
    return v


def _valor(v: Any) -> Valor:
    if isinstance(v, dict) and "decimal" in v:
        return Decimal(v["decimal"])
    if isinstance(v, dict) and "data" in v:
        return date.fromisoformat(v["data"])
    if isinstance(v, int | str) and not isinstance(v, bool):
        return v
    raise ValueError(f"valor congelado não suportado: {type(v).__name__}")


def congelar(casos: list[Caso], caminho: Path, *, conjunto: str, origem: str) -> None:
    dados = {
        "conjunto": conjunto,
        "origem": origem,
        "casos": [
            {
                "id": c.id,
                "cenario": c.cenario.id,
                "variante": c.variante,
                "tipo": c.cenario.tipo,
                "secoes": list(c.cenario.secoes),
                "limite": c.cenario.limite,
                "documento": c.doc.id,
                "paginas": list(c.doc.paginas),
                "tipo_extraido": c.doc.tipo_extraido,
                "extracao_status": c.doc.extracao_status,
                "campos": {k: _valor_json(v) for k, v in c.doc.campos.items()},
                "membros": sorted(c.doc.membros),
            }
            for c in casos
        ],
    }
    caminho.parent.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(dados, ensure_ascii=False, indent=1) + "\n"
    caminho.write_text(texto, encoding="utf-8", newline="\n")


def carregar(caminho: Path) -> tuple[str, list[Caso]]:
    """(origem, casos) de um conjunto congelado."""
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    casos = []
    for c in dados["casos"]:
        cenario = Cenario(
            id=c["cenario"],
            tipo=c["tipo"],
            secoes=tuple(c["secoes"]),
            titulos=(),
            corpo=(),
            limite=c["limite"],
        )
        doc = DocumentoParaClassificar(
            id=c["documento"],
            paginas=tuple(c["paginas"]),
            tipo_extraido=c["tipo_extraido"],
            extracao_status=c["extracao_status"],
            campos={k: _valor(v) for k, v in c["campos"].items()},
            membros=frozenset(c["membros"]),
        )
        casos.append(Caso(c["id"], cenario, c["variante"], doc))
    return str(dados["origem"]), casos
