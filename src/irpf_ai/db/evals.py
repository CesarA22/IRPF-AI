"""Gravação das rodadas de evals (#16): uma linha por rodada e uma por pergunta-ouro.

Independe do pacote `evals`: o runner converte as suas estruturas nestes registros. A rodada
e os casos entram numa transação só (ou tudo, ou nada).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.db.models import eval_case, eval_run


@dataclass(frozen=True, slots=True)
class EvalCaseRecord:
    caso_id: str
    acerto: bool
    abstencao: str  # "correta", "indevida", "faltou" ou "n/a" (semântica do runner)
    latencia_ms: float
    falhas: Sequence[str] = ()
    erro: str | None = None
    abstention_reason: str | None = None
    confidence: float | None = None
    request_id: str | None = None  # X-Request-ID da resposta (alvo http): cruza com chat_audit


@dataclass(frozen=True, slots=True)
class EvalRunRecord:
    alvo: Literal["http", "offline"]
    ambiente: str
    golden: str
    total: int
    acertos: int
    cobertura_citacao: float
    numeros_divergentes: int
    abstencoes_corretas: int
    abstencoes_esperadas: int
    abstencoes_indevidas: int
    p50_ms: float
    p95_ms: float
    custo_usd: float | None  # None: algum modelo sem preço
    resumo: dict[str, Any]
    casos: Sequence[EvalCaseRecord] = field(default_factory=tuple)
    agent_version: str | None = None
    versao_carga: str | None = None


async def gravar_rodada_eval(engine: AsyncEngine, rodada: EvalRunRecord) -> int:
    """Grava a rodada e os casos numa transação e devolve o id da rodada."""
    async with engine.begin() as conn:
        run_id: int = (
            await conn.execute(
                insert(eval_run)
                .values(
                    alvo=rodada.alvo,
                    ambiente=rodada.ambiente,
                    golden=rodada.golden,
                    agent_version=rodada.agent_version,
                    versao_carga=rodada.versao_carga,
                    total=rodada.total,
                    acertos=rodada.acertos,
                    cobertura_citacao=rodada.cobertura_citacao,
                    numeros_divergentes=rodada.numeros_divergentes,
                    abstencoes_corretas=rodada.abstencoes_corretas,
                    abstencoes_esperadas=rodada.abstencoes_esperadas,
                    abstencoes_indevidas=rodada.abstencoes_indevidas,
                    p50_ms=rodada.p50_ms,
                    p95_ms=rodada.p95_ms,
                    custo_usd=rodada.custo_usd,
                    resumo=rodada.resumo,
                )
                .returning(eval_run.c.id)
            )
        ).scalar_one()
        if rodada.casos:
            await conn.execute(
                insert(eval_case),
                [
                    {
                        "run_id": run_id,
                        "caso_id": caso.caso_id,
                        "acerto": caso.acerto,
                        "abstencao": caso.abstencao,
                        "falhas": list(caso.falhas),
                        "latencia_ms": caso.latencia_ms,
                        "erro": caso.erro,
                        "abstention_reason": caso.abstention_reason,
                        "confidence": caso.confidence,
                        "request_id": caso.request_id,
                    }
                    for caso in rodada.casos
                ],
            )
    return run_id
