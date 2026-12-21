"""Teste de fumaça do gateway contra a OpenAI real, com dado sintético.

Uma chamada estruturada (tier fast) e um embedding, sem cache. Imprime só o consumo.

    railway run -e development -s <servico-api> -- uv run python -m irpf_ai.llm.smoke
"""

import asyncio
import json
import sys

from pydantic import BaseModel

from irpf_ai.core.config import get_settings
from irpf_ai.llm.gateway import get_gateway
from irpf_ai.llm.prompts import load_prompt
from irpf_ai.llm.usage import track_usage


class Eco(BaseModel):
    ok: bool
    eco: str


async def run() -> int:
    settings = get_settings()
    gateway = get_gateway(settings)
    texto = "teste de fumaça 123"
    try:
        with track_usage() as uso:
            result = await gateway.generate_structured(
                prompt=load_prompt("llm.smoke", "v1"),
                variables={"texto": texto},
                schema=Eco,
                tier="fast",
                cache=False,
            )
            vectors = await gateway.embed([texto], cache=False)
    finally:
        await gateway.aclose()
    report = {
        "structured_ok": result.value.ok and result.value.eco == texto,
        "embedding_dims": len(vectors.vectors[0]),
        "expected_dims": settings.openai_embedding_dimensions,
        "calls": [u.model_dump(exclude_none=True) for u in uso.calls],
        "total_cost_usd": uso.total_cost_usd,
        "unpriced_calls": uso.unpriced_calls,
    }
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    ok = report["structured_ok"] and report["embedding_dims"] == report["expected_dims"]
    return 0 if ok else 1


def main() -> None:
    raise SystemExit(asyncio.run(run()))


if __name__ == "__main__":
    main()
