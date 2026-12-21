"""CLI dos pipelines de conhecimento: ``uv run python -m irpf_ai.pipelines <etapa> --env development``."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import structlog
from pydantic import ValidationError

from irpf_ai.core.config import get_settings
from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines.carga import executar_no_railway
from irpf_ai.pipelines.coleta.crawler import BuscadorEducado, Escopo, coletar, novo_cliente
from irpf_ai.pipelines.comum import hoje, ultimo_snapshot
from irpf_ai.pipelines.config import CAMINHO_PADRAO, carregar_config
from irpf_ai.pipelines.extracao.receita import extrair_receita
from irpf_ai.pipelines.sinteticos import (
    GABARITO_PADRAO,
    SPEC_PADRAO,
    carregar_spec,
    gabarito_yaml,
    gerar,
    plano_sintetico,
)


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
        "--snapshot",
        help="diretório do snapshot, ex.: 2026-12-21 ou 2026-12-21-amostra (padrão: o completo mais recente)",
    )

    s = sub.add_parser(
        "sinteticos",
        parents=[comum],
        help="gera os dossiês sintéticos do Grafo 2 (plano + gabarito); --carregar grava no --env",
    )
    s.add_argument("--spec", type=Path, default=SPEC_PADRAO)
    s.add_argument("--gabarito", type=Path, default=GABARITO_PADRAO)
    s.add_argument(
        "--carregar",
        action="store_true",
        help="executa o plano no Neo4j do --env pelo container da api (sem isto: dry-run)",
    )
    return p


def _pseudonimizador(env: str) -> Callable[[str], str]:
    """``pseudonimizar_cpf`` com a PSEUDONIMO_KEY do ambiente de destino.

    As variáveis carregadas (``APP_ENV``) precisam ser as do ``--env``: a chave é diferente
    em cada ambiente, e um plano rotulado staging com pseudônimos de development passaria
    pela checagem do executor.
    """
    try:
        settings = get_settings()
    except ValidationError as e:
        raise SystemExit(f"PSEUDONIMO_KEY ausente: rode com `railway run -e {env} -- ...`") from e
    if settings.app_env != env:
        raise SystemExit(
            f"variáveis de {settings.app_env!r}, destino {env!r}: rode com `railway run -e {env}`"
        )
    return pseudonimizar_cpf


def _etapa_sinteticos(args: argparse.Namespace) -> dict[str, Any]:
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    gerado = gerar(carregar_spec(args.spec), _pseudonimizador(args.env))
    args.gabarito.parent.mkdir(parents=True, exist_ok=True)
    args.gabarito.write_text(gabarito_yaml(gerado), encoding="utf-8", newline="\n")
    plano = plano_sintetico(gerado, args.env)
    destino = args.data_dir / "cache" / f"plano-sinteticos-{args.env}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
    saida: dict[str, Any] = {
        "versao_carga": gerado.versao_carga,
        "dossies": len(gerado.gabarito["dossies"]),
        "nos": dict(sorted(Counter(n.label for n in gerado.nos).items())),
        "relacoes": dict(sorted(Counter(r.tipo for r in gerado.rels).items())),
        "supressoes": len(gerado.gabarito["supressoes"]),
        "divergencias": len(gerado.gabarito["divergencias"]),
        "plano": str(destino),
        "gabarito": str(args.gabarito),
        "carregado": False,
    }
    if args.carregar:
        saida["carga"] = executar_no_railway(plano, args.env)
        saida["carregado"] = True
    return saida


def _etapa_coleta(args: argparse.Namespace) -> dict[str, Any]:
    cfg = carregar_config(args.config)
    # Amostra (recorte) vai para snapshot próprio: nunca encolhe a coleta completa do dia.
    parcial = args.max_paginas is not None or args.sem_perguntao
    nome = hoje().isoformat() + ("-amostra" if parcial else "")
    destino = args.data_dir / "raw" / "receita" / nome
    with novo_cliente(cfg.coleta) as cliente:
        buscador = BuscadorEducado(cliente=cliente, cfg=cfg.coleta, escopo=Escopo.da_config(cfg))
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
                "candidatos_recusados": pr.candidatos_recusados,
                "capitulos_desconhecidos": pr.capitulos_desconhecidos,
            },
            "unidades": rel.unidades,
            "falhas": rel.falhas,
        }
    }


def main(argv: Sequence[str] | None = None) -> int:
    # stdout leva só o JSON do resultado (para ``| jq``); logs vão para o stderr. O stream é
    # resolvido a cada logger, não fixado na configuração.
    structlog.configure(logger_factory=lambda *_: structlog.PrintLogger(sys.stderr))
    args = _parser().parse_args(argv)
    etapas = {
        "coleta": _etapa_coleta,
        "extracao": _etapa_extracao,
        "sinteticos": _etapa_sinteticos,
    }
    resultado = etapas[args.etapa](args)
    saida = {"etapa": args.etapa, "env": args.env, **resultado}
    sys.stdout.write(json.dumps(saida, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
