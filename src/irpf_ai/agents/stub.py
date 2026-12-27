"""Agente de respostas provisório, até o #13 entrar.

Determinístico e honesto: sempre se abstém, sem chamar modelo nem grafo. Serve para o
`/v1/chat` rodar ponta a ponta (SSE, memória, auditoria) antes do agente real.
"""

from collections.abc import AsyncIterator

from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    DoneEvent,
    StatusEvent,
    TokenEvent,
    VerificationEvent,
)

STUB_VERSION = "stub-0"
STUB_ANSWER = (
    "Ainda não consigo responder: o agente de respostas está em construção. "
    "Precisa de revisão humana."
)


class StubAnswerAgent:
    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield StatusEvent(stage="roteando")
        yield VerificationEvent(steps=[], confidence=0.0)
        yield TokenEvent(text=STUB_ANSWER)
        yield DoneEvent(
            result=AnswerResult(
                answer=STUB_ANSWER,
                confidence=0.0,
                usage_calls=[],
                agent_version=STUB_VERSION,
                abstained=True,
                abstention_reason="sem_contexto",
            )
        )
