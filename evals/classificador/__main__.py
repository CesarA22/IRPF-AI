"""Mede o Classificador primário (#92) no conjunto sintético e imprime o relatório.

```bash
# offline, com o seed versionado (e o seed privado, se existir, para as pastas)
uv run python -m evals.classificador
# com a taxonomia do Grafo 1 do ambiente (pastas inclusive), de dentro do container da api
railway ssh -e development -s api -- sh -c "cd /app && python -m evals.classificador --grafo"
```

O JSON por caso (``--json``) traz só ids, códigos e seções: nunca a pasta nem o texto.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from evals.classificador import avaliacao, sinteticos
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
    args = p.parse_args(argv)

    if args.grafo:
        tax = asyncio.run(_do_grafo())
        origem = "taxonomia do Grafo 1"
    else:
        tax = taxonomia.de_seed(carregar_seed(DIR_PADRAO), carregar_pastas(args.privado))
        origem = "taxonomia do seed versionado"
    casos = sinteticos.gerar(sinteticos.carregar(), semente=args.semente)
    resultados = avaliacao.avaliar(casos, tax)
    com_pastas = any(t.pasta for t in tax.tipos.values())
    sys.stdout.write(avaliacao.relatorio(resultados, com_pastas=com_pastas, origem=origem))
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
