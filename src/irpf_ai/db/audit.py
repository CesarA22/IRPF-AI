"""Auditoria do chat no Postgres: uma linha por pergunta, gravada depois do evento final.

O conteúdo vem só do evento final (`AnswerResult` do `done`, ou o código do `error`). Roda em
segundo plano (fora do caminho crítico) e é idempotente por `evento_id`, a identidade interna da
pergunta. O `request_id` é só correlação: o cliente pode repetir o X-Request-ID.

Sem CPF em claro: a pergunta já chega pseudonimizada, mas resposta e citações vêm do agente, e
trechos de documento podem trazer CPF de terceiros. Por isso todo texto da linha, inclusive
dentro do JSON do resultado, passa de novo pelo sanitizador (`pseudonimizar_texto`), que troca
só CPF válido: CNPJ e refs como `PessoaJuridica:<cnpj>` continuam rastreáveis.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.api.chat_service import ChatOutcome
from irpf_ai.db.models import chat_audit

Sanitizer = Callable[[str], str]


def _texto(texto: str, sanitize: Sanitizer) -> str:
    # U+0000 não cabe em TEXT nem JSONB do Postgres: sairia sem linha de auditoria.
    return sanitize(texto.replace("\x00", ""))


def _sanitizar(valor: Any, sanitize: Sanitizer) -> Any:
    if isinstance(valor, str):
        return _texto(valor, sanitize)
    if isinstance(valor, dict):
        # Chaves de JSON também vêm do agente (ex.: props de uma citação).
        return {
            (_texto(chave, sanitize) if isinstance(chave, str) else chave): _sanitizar(
                item, sanitize
            )
            for chave, item in valor.items()
        }
    if isinstance(valor, list):
        return [_sanitizar(item, sanitize) for item in valor]
    return valor


def audit_row(outcome: ChatOutcome, sanitize: Sanitizer) -> dict[str, Any]:
    resultado = outcome.result
    linha: dict[str, Any] = {
        "evento_id": outcome.evento_id,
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
    return {coluna: _sanitizar(valor, sanitize) for coluna, valor in linha.items()}


class PostgresChatAudit:
    def __init__(self, engine: AsyncEngine, *, sanitize: Sanitizer) -> None:
        self._engine = engine
        self._sanitize = sanitize

    async def record(self, outcome: ChatOutcome) -> None:
        comando = (
            insert(chat_audit)
            .values(**audit_row(outcome, self._sanitize))
            .on_conflict_do_nothing(index_elements=["evento_id"])
        )
        async with self._engine.begin() as conn:
            await conn.execute(comando)
