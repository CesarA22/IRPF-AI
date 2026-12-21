"""Uma pergunta do chat, de ponta a ponta, sem HTTP.

Ordem (ADR 0002, seções 1, 2 e 7):
1. sanitiza a pergunta (CPF vira pseudônimo) antes de qualquer outra etapa;
2. carrega o histórico da conversa (falha de memória degrada para "sem histórico");
3. repassa os eventos do agente, cada um revalidado numa cópia independente;
4. garante um único evento final (`done` ou `error`) e o prazo total;
5. depois do evento final, grava memória e auditoria em segundo plano.

O prazo vale só para a espera pelo próximo evento do agente, nunca em volta do `yield`:
um timeout que dispara durante o envio ao cliente cancelaria a tarefa errada.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import ValidationError

from irpf_ai.agents.contract import (
    AGENT_EVENT_ADAPTER,
    AgentEvent,
    AnswerAgent,
    AnswerRequest,
    AnswerResult,
    DoneEvent,
    ErrorEvent,
    Turn,
)
from irpf_ai.core.logging import get_logger

log = get_logger(__name__)

Sanitizer = Callable[[str], str]
OutcomeStatus = Literal["done", "error", "timeout", "disconnected"]

ERRO_TEMPO = ErrorEvent(code="tempo_esgotado", message="A resposta passou do tempo limite.")
ERRO_SEM_RESPOSTA = ErrorEvent(code="agente_sem_resposta", message="O agente não respondeu.")
ERRO_RESPOSTA_INVALIDA = ErrorEvent(
    code="resposta_invalida", message="A resposta do agente não passou na validação."
)
ERRO_INTERNO = ErrorEvent(code="erro_interno", message="Erro interno.")


class ConversationMemory(Protocol):
    async def history(self, conversation_id: str) -> list[Turn]: ...

    async def append(self, conversation_id: str, turns: Sequence[Turn]) -> None: ...


@dataclass(frozen=True, slots=True)
class ChatOutcome:
    """O que a auditoria recebe. A pergunta já está sanitizada."""

    request_id: str
    conversation_id: str
    question: str
    status: OutcomeStatus
    error_code: str | None
    result: AnswerResult | None
    latency_ms: float  # até o evento final (ou até a desconexão)


class ChatAudit(Protocol):
    async def record(self, outcome: ChatOutcome) -> None: ...


class NoMemory:
    """Sem memória: toda pergunta é a primeira da conversa."""

    async def history(self, conversation_id: str) -> list[Turn]:
        return []

    async def append(self, conversation_id: str, turns: Sequence[Turn]) -> None:
        return None


class NoAudit:
    async def record(self, outcome: ChatOutcome) -> None:
        return None


async def _fechar(eventos: AsyncIterator[AgentEvent]) -> None:
    aclose = getattr(eventos, "aclose", None)
    if aclose is not None:
        await aclose()


def revalidar(evento: AgentEvent) -> AgentEvent:
    """Cópia independente e revalidada: pega mutação feita depois da construção."""
    return AGENT_EVENT_ADAPTER.validate_python(AGENT_EVENT_ADAPTER.dump_python(evento))


class ChatService:
    def __init__(
        self,
        agent: AnswerAgent,
        *,
        sanitize: Sanitizer,
        memory: ConversationMemory,
        audit: ChatAudit,
        timeout_s: float,
        agent_deadline_s: float,
    ) -> None:
        self._agent = agent
        self._sanitize = sanitize
        self._memory = memory
        self._audit = audit
        self._timeout_s = timeout_s
        self._agent_deadline_s = agent_deadline_s
        self._background: set[asyncio.Task[None]] = set()

    async def stream(
        self, question: str, *, conversation_id: str, request_id: str
    ) -> AsyncIterator[AgentEvent]:
        inicio = time.perf_counter()
        limite = asyncio.get_running_loop().time() + self._timeout_s
        pergunta = self._sanitize(question)
        final: AgentEvent | None = None
        status: OutcomeStatus = "error"

        def concluir() -> None:
            resultado = final.result if isinstance(final, DoneEvent) else None
            outcome = ChatOutcome(
                request_id=request_id,
                conversation_id=conversation_id,
                question=pergunta,
                status=status,
                error_code=final.code if isinstance(final, ErrorEvent) else None,
                result=resultado,
                latency_ms=round((time.perf_counter() - inicio) * 1000, 2),
            )
            self._spawn(self._depois(outcome))

        try:
            history = await self._history(conversation_id, limite)
            request = AnswerRequest(
                question=pergunta,
                conversation_id=conversation_id,
                history=history,
                request_id=request_id,
                deadline=time.monotonic() + self._agent_deadline_s,
            )
            eventos = self._agent.answer(request)
            try:
                while final is None:
                    try:
                        async with asyncio.timeout_at(limite):
                            evento = revalidar(await anext(eventos))
                    except StopAsyncIteration:
                        break
                    if isinstance(evento, DoneEvent | ErrorEvent):
                        final = evento
                    yield evento
            finally:
                # Depois do evento final (ou numa falha), o agente é encerrado na hora.
                await _fechar(eventos)
            if final is None:
                final = ERRO_SEM_RESPOSTA
                yield final
            status = "done" if isinstance(final, DoneEvent) else "error"
        except TimeoutError:
            final, status = ERRO_TEMPO, "timeout"
            yield final
        except ValidationError:
            log.error("chat_evento_invalido")
            final = ERRO_RESPOSTA_INVALIDA
            yield final
        except (asyncio.CancelledError, GeneratorExit):
            status = "disconnected"  # cliente saiu (ou o servidor está encerrando)
            raise
        except Exception as exc:
            log.error("chat_agente_falhou", exc_info=exc)
            final = ERRO_INTERNO
            yield final
        finally:
            concluir()

    async def _history(self, conversation_id: str, limite: float) -> list[Turn]:
        try:
            async with asyncio.timeout_at(limite):
                return await self._memory.history(conversation_id)
        except TimeoutError:
            raise
        except Exception as exc:
            # Memória fora do ar não derruba o chat: segue sem histórico.
            log.warning("chat_memoria_indisponivel", exc_info=exc)
            return []

    async def _depois(self, outcome: ChatOutcome) -> None:
        tarefas: list[Awaitable[None]] = [self._audit.record(outcome)]
        if outcome.result is not None:
            turnos = [
                Turn(role="user", content=outcome.question),
                Turn(role="assistant", content=outcome.result.answer),
            ]
            tarefas.append(self._memory.append(outcome.conversation_id, turnos))
        for resultado in await asyncio.gather(*tarefas, return_exceptions=True):
            if isinstance(resultado, Exception):
                log.error("chat_pos_resposta_falhou", exc_info=resultado)

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def aclose(self, timeout_s: float = 5.0) -> None:
        """Espera a auditoria e a memória pendentes (shutdown)."""
        if self._background:
            await asyncio.wait(set(self._background), timeout=timeout_s)
