"""Perfil público dos eventos do `/v1/chat` (#137, #162).

Ao navegador vai só o que a interface usa, em TODOS os eventos do stream. No `done`: texto,
afirmações, citações (rótulo e trecho), tabelas, verificação, confiança e abstenção. Na
`verification`, os passos e a confiança, sem os componentes dela (ADR 0002). No `title`, o
título e se é provisório, sem a origem. `status`, `citations`, `token` e `error` já só têm o
que a interface usa e vão como estão (o teste de contrato fixa a lista de cada um). As consultas com o Cypher, o custo, as versões de
prompt e de modelo, a latência por etapa, a rota, a versão da carga e o bloco de cache ficam no
`AnswerResult` completo, que continua na auditoria do Postgres, na conversa gravada e no
playground (que chama o `ChatService` dentro do processo).

É uma lista PERMITIDA: um campo novo no `AnswerResult` não chega ao navegador sem entrar aqui.
O perfil completo pelo HTTP só sai para os evals, com o token de serviço (`EVALS_TOKEN`).
"""

import hmac
from typing import Literal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.contract import (
    AbstentionReason,
    AgentEvent,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
    NonEmpty,
    Score,
    Tabela,
    TitleEvent,
    VerificationEvent,
    VerificationStep,
)
from irpf_ai.core.config import Settings

EVALS_TOKEN_HEADER = "X-Evals-Token"  # noqa: S105  (nome do header, não o token)


class ResultadoPublico(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    answer: str
    claims: list[ClaimOut]
    citations: list[Citation]
    tables: list[Tabela]
    verification: list[VerificationStep]
    confidence: Score
    abstained: bool
    abstention_reason: AbstentionReason | None

    @classmethod
    def de(cls, resultado: AnswerResult) -> "ResultadoPublico":
        return cls(**{campo: getattr(resultado, campo) for campo in cls.model_fields})


class DonePublico(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    type: Literal["done"] = "done"
    result: ResultadoPublico


class VerificacaoPublica(BaseModel):
    """A `verification` sem os componentes da confiança (ADR 0002)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: Literal["verification"] = "verification"
    steps: list[VerificationStep]
    confidence: Score


class TituloPublico(BaseModel):
    """O `title` sem a origem (regra ou LLM): a interface só usa o texto e o provisório."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: Literal["title"] = "title"
    title: NonEmpty
    provisional: bool


EventoPublico = AgentEvent | DonePublico | VerificacaoPublica | TituloPublico


def publico(evento: AgentEvent) -> EventoPublico:
    """O evento como vai ao navegador, no perfil público."""
    if isinstance(evento, DoneEvent):
        return DonePublico(result=ResultadoPublico.de(evento.result))
    if isinstance(evento, VerificationEvent):
        return VerificacaoPublica(steps=evento.steps, confidence=evento.confidence)
    if isinstance(evento, TitleEvent):
        return TituloPublico(title=evento.title, provisional=evento.provisional)
    return evento


def perfil_completo(enviado: str | None, settings: Settings) -> bool:
    """O `done` completo só com o token de serviço dos evals; sem `EVALS_TOKEN`, nunca."""
    esperado = settings.evals_token
    if esperado is None or not enviado:
        return False
    return hmac.compare_digest(enviado.encode(), esperado.get_secret_value().encode())


__all__ = [
    "EVALS_TOKEN_HEADER",
    "DonePublico",
    "EventoPublico",
    "ResultadoPublico",
    "TituloPublico",
    "VerificacaoPublica",
    "perfil_completo",
    "publico",
]
