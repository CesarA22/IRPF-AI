"""CLI dos pipelines de conhecimento: ``uv run python -m irpf_ai.pipelines <etapa> --env development``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from irpf_ai.pipelines.coleta.crawler import BuscadorEducado, coletar, novo_cliente
from irpf_ai.pipelines.comum import hoje, ultimo_snapshot
from irpf_ai.pipelines.config import CAMINHO_PADRAO, carregar_config
from irpf_ai.pipelines.extracao.receita import extrair_receita


def _parser() -> argparse.ArgumentParser:
    # Opções comuns valem depois da etapa: `<etapa> --env development`.
    comum = argparse.ArgumentParser(add_help=False)
    comum.add_argument(
        "--env", choices=["development", "staging", "production"], default="development"
    )
    comum.add_argument("--data-dir", type=Path, default=Path("data"))
    comum.add_argument("--config", type=Path, default=CAMINHO_PADRAO)
    p = argparse.ArgumentParser(
        prog="irpf_ai.pipelines", description="Pipelines de carga do grafo de conhecimento"
    )
    sub = p.add_subparsers(dest="etapa", required=True)

    c = sub.add_parser(
        "coleta", parents=[comum], help="baixa as páginas públicas da Receita e o Perguntão"
    )
    c.add_argument("--max-paginas", type=int, default=None)
    c.add_argument("--sem-perguntao", action="store_true")
    c.add_argument(
        "--forcar", action="store_true", help="busca de novo o que já está no snapshot de hoje"
    )

    e = sub.add_parser(
        "extracao",
        parents=[comum],
        help="gera unidades com proveniência a partir dos snapshots",
    )
    e.add_argument("--fonte", choices=["receita"], default="receita")
    e.add_argument(
        "--snapshot", help="data AAAA-MM-DD do snapshot da Receita (padrão: o mais recente)"
    )
    return p


def _etapa_coleta(args: argparse.Namespace) -> dict[str, Any]:
    cfg = carregar_config(args.config)
    destino = args.data_dir / "raw" / "receita" / hoje().isoformat()
    with novo_cliente(cfg.coleta) as cliente:
        buscador = BuscadorEducado(cliente=cliente, cfg=cfg.coleta)
        caps = coletar(
            cfg,
            destino,
            buscador,
            max_paginas=args.max_paginas,
            incluir_perguntao=not args.sem_perguntao,
            reusar=not args.forcar,
        )
    return {
        "snapshot": str(destino),
        "capturas": len(caps),
        "ok": sum(c.status == 200 for c in caps),
        "duplicadas": sum(c.duplicata_de is not None for c in caps),
        "falhas": [f"{c.url}: {c.erro or c.status}" for c in caps if c.status != 200 or c.erro],
        "requisicoes": buscador.requisicoes,
    }


def _etapa_extracao(args: argparse.Namespace) -> dict[str, Any]:
    cfg = carregar_config(args.config)
    raiz = args.data_dir / "raw" / "receita"
    snapshot = raiz / args.snapshot if args.snapshot else ultimo_snapshot(raiz)
    if snapshot is None or not snapshot.is_dir():
        raise SystemExit("nenhum snapshot da Receita; rode a coleta antes")
    rel = extrair_receita(snapshot, cfg)
    pr = rel.perguntao
    return {
        "receita": {
            "snapshot": str(snapshot),
            "paginas": rel.paginas,
            "paginas_duplicadas": rel.paginas_duplicadas,
            "secoes": rel.secoes,
            "perguntao": None
            if pr is None
            else {
                "total": pr.total,
                "incluidas": pr.incluidas,
                "numeros_faltantes": pr.numeros_faltantes,
                "capitulos_desconhecidos": pr.capitulos_desconhecidos,
            },
            "unidades": rel.unidades,
            "falhas": rel.falhas,
        }
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    etapas = {"coleta": _etapa_coleta, "extracao": _etapa_extracao}
    resultado = etapas[args.etapa](args)
    saida = {"etapa": args.etapa, "env": args.env, **resultado}
    sys.stdout.write(json.dumps(saida, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
