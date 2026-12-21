"""Auditoria do chat no Postgres: uma linha por pergunta, gravada depois do evento final.

Roda em segundo plano (fora do caminho crítico). Idempotente por `request_id`.
"""

from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.api.chat_service import ChatOutcome
from irpf_ai.db.models import chat_audit


def audit_row(outcome: ChatOutcome) -> dict[str, Any]:
    resultado = outcome.result
    linha: dict[str, Any] = {
        "request_id": outcome.request_id,
        "conversation_id": outcome.conversation_id,
        "question": outcome.question,  # já sanitizada pelo ChatService
        "status": outcome.status,
        "error_code": outcome.error_code,
        "latency_ms": outcome.latency_ms,
        "route": [],
    }
    if resultado is not None:
        linha |= {
            "answer": resultado.answer,
            "abstained": resultado.abstained,
            "abstention_reason": resultado.abstention_reason,
            "confidence": resultado.confidence,
            "route": list(resultado.route),
            "cost_usd": resultado.cost_usd,
            "agent_version": resultado.agent_version,
            "versao_carga": resultado.versao_carga,
            "prompt_versions": dict(resultado.prompt_versions),
            "result": resultado.model_dump(mode="json"),
        }
    return linha


class PostgresChatAudit:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def record(self, outcome: ChatOutcome) -> None:
        comando = (
            insert(chat_audit)
            .values(**audit_row(outcome))
            .on_conflict_do_nothing(index_elements=["request_id"])
        )
        async with self._engine.begin() as conn:
            await conn.execute(comando)
