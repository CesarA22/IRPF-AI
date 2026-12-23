"""Mede o Classificador primário (#92) no conjunto sintético e imprime o relatório.

```bash
# offline, com o seed versionado (e o seed privado, se existir, para as pastas)
uv run python -m evals.classificador
# com a taxonomia do Grafo 1 do ambiente (pastas inclusive), de dentro do container da api
railway ssh -e development -s api -- sh -c "cd /app && python -m evals.classificador --grafo"
```

O relatório mostra sempre três conjuntos: o original do #111 e o holdout (congelados em
``conjuntos/``) e o de desenvolvimento (``cenarios.yaml``). A meta vale só no holdout, que
aparece apenas agregado. O holdout só é MEDIDO com ``--holdout-marco "<marco>"`` (fechamento
de PR de regras ou demo, no máximo uma vez por PR), que registra a medição em
``conjuntos/holdout_medicoes.yaml``; sem a flag, o relatório mostra o último marco e quantas
vezes o holdout já foi medido. O JSON por caso (``--json``) é só do desenvolvimento e traz ids,
códigos e seções: nunca a pasta nem o texto.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from evals.classificador import avaliacao, conjuntos, medicoes, sinteticos
from irpf_ai.agents.classificador import taxonomia
from irpf_ai.agents.classificador.modelos import Taxonomia
from irpf_ai.pipelines.seed import DIR_PADRAO, PRIVADO_PADRAO, carregar_pastas, carregar_seed


async def _do_grafo() -> Taxonomia:
    from irpf_ai.core.config import get_settings
    from irpf_ai.graph.client import GraphClient

    grafo = GraphClient.from_settings(get_settings())
    try:
        return await taxonomia.do_grafo(grafo)
    finally:
        await grafo.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.classificador")
    p.add_argument("--grafo", action="store_true", help="taxonomia do Neo4j do ambiente")
    p.add_argument("--privado", type=Path, default=PRIVADO_PADRAO, help="seed privado (pastas)")
    p.add_argument("--semente", type=int, default=7)
    p.add_argument("--json", type=Path, help="grava o resultado por caso (sem pasta nem texto)")
    p.add_argument(
        "--holdout-marco",
        metavar="MARCO",
        help="mede o holdout neste marco (fechamento de PR de regras, demo) e registra a medição",
    )
    p.add_argument(
        "--forcar",
        action="store_true",
        help="mede de novo um marco já medido (exige justificativa)",
    )
    p.add_argument("--justificativa", help="por que repetir a medição do marco (vai ao registro)")
    p.add_argument("--registro", type=Path, default=medicoes.REGISTRO, help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.forcar and not (args.justificativa or "").strip():
        p.error("--forcar exige --justificativa")
    if args.holdout_marco:
        # Antes de qualquer leitura: um marco já medido é recusado (uma medição por marco).
        ja = medicoes.do_marco(medicoes.carregar(args.registro), args.holdout_marco)
        if ja and not args.forcar:
            sys.stderr.write(
                f"recusado: o marco {args.holdout_marco!r} já foi medido (medição {ja[-1].n});"
                " o holdout não foi lido. Repetir só com --forcar --justificativa.\n"
            )
            return 3

    if args.grafo:
        tax = asyncio.run(_do_grafo())
        origem = "taxonomia do Grafo 1"
    else:
        tax = taxonomia.de_seed(carregar_seed(DIR_PADRAO), carregar_pastas(args.privado))
        origem = "taxonomia do seed versionado"
    casos = [
        *sinteticos.gerar(sinteticos.carregar(), semente=args.semente),
        *sinteticos.gerar(sinteticos.carregar(sinteticos.CENARIOS_LOTE2), semente=args.semente),
    ]
    resultados = avaliacao.avaliar(casos, tax)
    _, original = conjuntos.carregar(conjuntos.ORIGINAL)
    holdout = None
    if args.holdout_marco:  # só nos marcos, no máximo uma vez por PR (regra do Maestro)
        if not conjuntos.HOLDOUT.is_file():
            p.error("holdout congelado ausente")
        _, casos_holdout = conjuntos.carregar(conjuntos.HOLDOUT)
        holdout = avaliacao.avaliar(casos_holdout, tax)
        r = avaliacao.resumir(holdout)
        medicoes.registrar(
            args.holdout_marco,
            estrito=avaliacao.pct(r.estrito),
            cobertura=avaliacao.pct(r.cobertura),
            tipo=avaliacao.pct(avaliacao.acerto_do_tipo(holdout)),
            erradas=r.contagem.get("errado", 0),
            abstencoes=r.contagem.get("abstencao", 0),
            caminho=args.registro,
            justificativa=args.justificativa if args.forcar else None,
        )
    sys.stdout.write(
        avaliacao.relatorio(
            original=avaliacao.avaliar(original, tax),
            desenvolvimento=resultados,
            holdout=holdout,
            origem=origem,
            medicoes=medicoes.carregar(args.registro),
        )
    )
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        dados = [
            {
                "caso": r.caso.id,
                "situacao": r.situacao,
                "tipo_esperado": r.caso.cenario.tipo,
                "tipo_proposto": r.classificacao.tipo_codigo,
                "secoes_esperadas": sorted(r.esperadas),
                "secoes_propostas": sorted(r.propostas),
                "camada": r.classificacao.camada,
                "candidatos": list(r.classificacao.candidatos),
                "limite": r.caso.cenario.limite,
            }
            for r in resultados
        ]
        args.json.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
