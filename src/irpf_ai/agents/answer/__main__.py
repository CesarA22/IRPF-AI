"""Faz uma pergunta ao agente de respostas pela linha de comando.

Para preparar a demo e conferir respostas contra o grafo de um ambiente, sem passar pelo
`/v1/chat` (não grava memória nem auditoria e não usa cache de resposta):

```bash
uv run python -m irpf_ai.agents.answer "Quais tipos de ativo existem e quem os usa?"
railway ssh -e development -s api -- python -m irpf_ai.agents.answer "O que falta no CT-001?"
```

Imprime a resposta, a trilha de verificação, a confiança, as consultas e a latência por etapa;
`--json` imprime o `AnswerResult` inteiro. Os estágios vão para o stderr.
"""

import argparse
import asyncio
import logging
import sys
import time
import uuid
from collections.abc import Sequence

from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.contract import AnswerRequest, AnswerResult, DoneEvent, StatusEvent
from irpf_ai.core.config import get_settings
from irpf_ai.core.logging import configure_logging
from irpf_ai.graph.client import GraphClient


def _relatorio(r: AnswerResult) -> str:
    linhas = [r.answer, "", "---"]
    if r.abstained:
        linhas.append(f"ABSTENÇÃO: {r.abstention_reason}")
    linhas.append(f"confiança: {r.confidence:.2f} · rota: {', '.join(r.route) or '—'}")
    linhas += [f"verificação [{'ok' if p.ok else 'FALHOU'}] {p.regra}" for p in r.verification]
    linhas += [f"{q.ref}: {q.ferramenta} ({q.linhas} linhas, {q.latency_ms} ms)" for q in r.queries]
    linhas.append(f"citações: {len(r.citations)} · latência (ms): {r.latency_ms}")
    return "\n".join(linhas)


async def perguntar(pergunta: str, *, prazo_s: float) -> AnswerResult:
    settings = get_settings()
    grafo = GraphClient.from_settings(settings)
    try:
        agente = AgenteRespostas(grafo, settings)
        request = AnswerRequest(
            question=pergunta,
            request_id=f"cli-{uuid.uuid4().hex[:12]}",
            deadline=time.monotonic() + prazo_s,
        )
        result: AnswerResult | None = None
        async for evento in agente.answer(request):
            if isinstance(evento, StatusEvent):
                sys.stderr.write(f"[{evento.stage}]\n")
            elif isinstance(evento, DoneEvent):
                result = evento.result
        assert result is not None  # noqa: S101 - o agente sempre termina com `done`
        return result
    finally:
        await grafo.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m irpf_ai.agents.answer")
    parser.add_argument("pergunta")
    parser.add_argument("--json", action="store_true", help="imprime o AnswerResult inteiro")
    parser.add_argument("--prazo", type=float, default=8.0, help="orçamento em segundos")
    args = parser.parse_args(argv)
    # Logs no stderr: o stdout fica só com a resposta (o `--json` precisa ser JSON puro).
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.use_json_logs)
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setStream(sys.stderr)
    result = asyncio.run(perguntar(args.pergunta, prazo_s=args.prazo))
    sys.stdout.write((result.model_dump_json(indent=2) if args.json else _relatorio(result)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
