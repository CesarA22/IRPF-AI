"""Uma pergunta do chat, de ponta a ponta, sem HTTP.

Ordem (ADR 0002, seções 1, 2 e 7):
1. sanitiza a pergunta (CPF vira pseudônimo) antes de qualquer outra etapa;
2. carrega o histórico da conversa (falha de memória degrada para "sem histórico");
3. repassa os eventos do agente, cada um revalidado numa cópia independente;
4. garante um único evento final (`done` ou `error`) e o prazo total;
5. grava memória e auditoria em segundo plano, fora do caminho crítico. As gravações de
   memória de uma conversa rodam em ordem e a leitura seguinte espera a anterior.

O prazo vale só para a espera pelo próximo evento do agente, nunca em volta do `yield`:
um timeout que dispara durante o envio ao cliente cancelaria a tarefa errada. Os dois
prazos (teto total e orçamento do agente) contam da entrada, e o saldo é conferido antes e
depois de cada espera.
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import ValidationError

from irpf_ai.agents.contract import (
    AGENT_EVENT_ADAPTER,
    AgentEvent,
    AnswerAgent,
    AnswerRequest,
    AnswerResult,
    CitationsEvent,
    DoneEvent,
    ErrorEvent,
    TokenEvent,
    Turn,
    VerificationEvent,
)
from irpf_ai.core.logging import get_logger
from irpf_ai.db.conversas import Abertura
from irpf_ai.llm.errors import LLMQuotaError

log = get_logger(__name__)

Sanitizer = Callable[[str], str]
OutcomeStatus = Literal["done", "error", "timeout", "disconnected"]

ERRO_TEMPO = ErrorEvent(code="tempo_esgotado", message="A resposta passou do tempo limite.")
ERRO_SEM_RESPOSTA = ErrorEvent(code="agente_sem_resposta", message="O agente não respondeu.")
ERRO_RESPOSTA_INVALIDA = ErrorEvent(
    code="resposta_invalida", message="A resposta do agente não passou na validação."
)
ERRO_INTERNO = ErrorEvent(code="erro_interno", message="Erro interno.")
# Critério herdado do #32: conta do provedor sem crédito tem código e mensagem próprios.
ERRO_LLM_INDISPONIVEL = ErrorEvent(code="llm_indisponivel", message=LLMQuotaError.user_message)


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
    # Identidade da pergunta na auditoria. O request_id é correlação externa e pode repetir
    # (o cliente escolhe o X-Request-ID); a idempotência é por este id interno.
    evento_id: str = field(default_factory=lambda: uuid.uuid4().hex)


class ChatAudit(Protocol):
    async def record(self, outcome: ChatOutcome) -> None: ...


class ConversaStore(Protocol):
    """Onde os turnos viram mensagens da conversa (#59). Ver `irpf_ai.db.conversas`."""

    async def abrir(
        self,
        *,
        conversa_id: str,
        nova: bool,
        turno_id: str,
        pergunta: str,
        request_id: str,
        titulo_provisorio: str,
    ) -> Abertura: ...

    async def concluir(
        self,
        *,
        conversa_id: str,
        turno_id: str,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
        request_id: str,
    ) -> None: ...

    async def gravar_titulo(self, conversa_id: str, titulo: str, origem: str) -> bool: ...


class NoConversas:
    """Sem gravação de conversas (testes): todo turno é o primeiro, nada é gravado."""

    async def abrir(
        self,
        *,
        conversa_id: str,
        nova: bool,
        turno_id: str,
        pergunta: str,
        request_id: str,
        titulo_provisorio: str,
    ) -> Abertura:
        return Abertura(
            numero=1,
            perguntas=[pergunta],
            titulo=titulo_provisorio,
            titulo_origem="provisorio",
            resultado=None,
        )

    async def concluir(
        self,
        *,
        conversa_id: str,
        turno_id: str,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
        request_id: str,
    ) -> None:
        return None

    async def gravar_titulo(self, conversa_id: str, titulo: str, origem: str) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class TurnoAberto:
    """Um turno pronto para o stream: pergunta sanitizada, prazos e o que o banco sabe dele."""

    conversation_id: str
    request_id: str
    turno_id: str
    pergunta: str
    abertura: Abertura
    inicio: float  # perf_counter da entrada
    limite: float  # loop.time() do teto total
    deadline_agente: float  # time.monotonic() do orçamento do agente


def titulo_inicial(pergunta: str, limite: int = 60) -> str:
    """Começo da pergunta, cortado em palavra inteira (o #60 troca por um título melhor)."""
    texto = " ".join(pergunta.split())
    if len(texto) <= limite:
        return texto or "Nova conversa"
    corte = texto[:limite].rsplit(" ", 1)[0] or texto[:limite]
    return corte + "..."


class NoMemory:
    """Sem memória: toda pergunta é a primeira da conversa."""

    async def history(self, conversation_id: str) -> list[Turn]:
        return []

    async def append(self, conversation_id: str, turns: Sequence[Turn]) -> None:
        return None


class NoAudit:
    async def record(self, outcome: ChatOutcome) -> None:
        return None


async def _proximo(eventos: AsyncIterator[AgentEvent], limite: float) -> AgentEvent | None:
    """Próximo evento do agente dentro do teto total, revalidado; None quando ele termina.

    O saldo é conferido antes e depois da espera: um `timeout_at` vencido só cancela na
    próxima suspensão, e o agente pode responder sem suspender (por exemplo, depois de um
    envio lento ao cliente).
    """
    loop = asyncio.get_running_loop()
    if loop.time() >= limite:
        raise TimeoutError
    try:
        async with asyncio.timeout_at(limite):
            evento = await anext(eventos)
    except StopAsyncIteration:
        return None
    if loop.time() >= limite:
        raise TimeoutError
    return revalidar(evento)


def _erro_publico(exc: Exception) -> ErrorEvent:
    """Erro que o cliente e a auditoria recebem. Nunca a mensagem da exceção."""
    if isinstance(exc, TimeoutError):
        return ERRO_TEMPO
    if isinstance(exc, ValidationError):
        log.error("chat_evento_invalido")
        return ERRO_RESPOSTA_INVALIDA
    if isinstance(exc, LLMQuotaError):
        log.warning("chat_llm_sem_cota", exc_info=exc)
        return ERRO_LLM_INDISPONIVEL
    log.error("chat_agente_falhou", exc_info=exc)
    return ERRO_INTERNO


async def _fechar_agente(eventos: AsyncIterator[AgentEvent]) -> None:
    """Encerra o agente. Falha na limpeza é registrada e nunca vira um evento final."""
    try:
        await _fechar(eventos)
    except Exception as exc:
        log.error("chat_agente_falhou_ao_fechar", exc_info=exc)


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
        conversas: ConversaStore | None = None,
    ) -> None:
        self._agent = agent
        self._sanitize = sanitize
        self._memory = memory
        self._audit = audit
        self._conversas = conversas
        self._timeout_s = timeout_s
        self._agent_deadline_s = agent_deadline_s
        self._background: set[asyncio.Task[None]] = set()
        # Última gravação de memória pendente por conversa: as gravações de uma conversa
        # rodam em ordem, e a leitura seguinte espera a anterior (só no mesmo processo).
        self._memoria_pendente: dict[str, asyncio.Task[None]] = {}

    async def iniciar(
        self,
        question: str,
        *,
        conversation_id: str,
        nova: bool,
        turno_id: str | None,
        request_id: str,
    ) -> TurnoAberto:
        """Sanitiza a pergunta e abre o turno na conversa, antes do stream.

        Levanta ConversaNaoEncontradaError (conversation_id inexistente ou excluída) e
        TurnoEmAndamentoError (o mesmo turno_id ainda em andamento noutro stream).
        """
        # Os dois prazos contam da entrada: o do agente (menor) nunca passa do teto total.
        inicio = time.perf_counter()
        limite = asyncio.get_running_loop().time() + self._timeout_s
        deadline_agente = time.monotonic() + self._agent_deadline_s
        pergunta = self._sanitize(question)
        turno = turno_id or uuid.uuid4().hex
        if self._conversas is None:
            abertura = Abertura(
                numero=1,
                perguntas=[pergunta],
                titulo=titulo_inicial(pergunta),
                titulo_origem="provisorio",
                resultado=None,
            )
        else:
            abertura = await self._conversas.abrir(
                conversa_id=conversation_id,
                nova=nova,
                turno_id=turno,
                pergunta=pergunta,
                request_id=request_id,
                titulo_provisorio=titulo_inicial(pergunta),
            )
        return TurnoAberto(
            conversation_id=conversation_id,
            request_id=request_id,
            turno_id=turno,
            pergunta=pergunta,
            abertura=abertura,
            inicio=inicio,
            limite=limite,
            deadline_agente=deadline_agente,
        )

    async def stream(
        self, question: str, *, conversation_id: str, request_id: str
    ) -> AsyncIterator[AgentEvent]:
        """Atalho: abre um turno novo e responde (conversa nova, sem turno_id)."""
        turno = await self.iniciar(
            question,
            conversation_id=conversation_id,
            nova=True,
            turno_id=None,
            request_id=request_id,
        )
        interno = self.stream_turno(turno)
        try:
            async for evento in interno:
                yield evento
        finally:
            # Fechar este gerador (desconexão) fecha o interno, e com ele o agente.
            await _fechar(interno)

    async def stream_turno(self, turno: TurnoAberto) -> AsyncIterator[AgentEvent]:
        if turno.abertura.resultado is not None:
            # Reenvio de um turno já respondido: a resposta gravada, sem chamar o agente.
            async for gravado in self._reemitir(turno.abertura.resultado):
                yield gravado
            return
        conversation_id, request_id = turno.conversation_id, turno.request_id
        inicio, limite, pergunta = turno.inicio, turno.limite, turno.pergunta
        deadline_agente = turno.deadline_agente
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
                deadline=deadline_agente,
            )
            eventos = self._agent.answer(request)
            try:
                while final is None:
                    evento = await _proximo(eventos, limite)
                    if evento is None:
                        break
                    if isinstance(evento, DoneEvent | ErrorEvent):
                        # Estado final fixado ANTES de emitir: nada depois o substitui.
                        final = evento
                        status = "done" if isinstance(evento, DoneEvent) else "error"
                    if isinstance(evento, DoneEvent):
                        # A gravação fica pendente ANTES de o cliente receber o `done`: a
                        # próxima pergunta desta conversa já a encontra e espera por ela.
                        self._gravar_memoria(conversation_id, pergunta, evento.result)
                        await self._concluir_turno(turno, "respondida", None, evento.result)
                    elif isinstance(evento, ErrorEvent):
                        await self._concluir_turno(turno, "erro", evento.code, None)
                    yield evento
            finally:
                await _fechar_agente(eventos)
            if final is None:
                final = ERRO_SEM_RESPOSTA
                await self._concluir_turno(turno, "erro", final.code, None)
                yield final
        except (asyncio.CancelledError, GeneratorExit):
            status = "disconnected"  # cliente saiu (ou o servidor está encerrando)
            if final is None:
                self._spawn(self._concluir_turno(turno, "interrompida", None, None))
            raise
        except Exception as exc:
            if final is not None:
                # O evento final já saiu: nunca há um segundo final; a falha só é registrada.
                log.error("chat_falha_depois_do_final", exc_info=exc)
            else:
                final = _erro_publico(exc)
                status = "timeout" if final is ERRO_TEMPO else "error"
                await self._concluir_turno(turno, "erro", final.code, None)
                yield final
        finally:
            concluir()

    async def _history(self, conversation_id: str, limite: float) -> list[Turn]:
        pendente = self._memoria_pendente.get(conversation_id)
        try:
            async with asyncio.timeout_at(limite):
                if pendente is not None:
                    # O turno anterior desta conversa entra antes da leitura. O shield
                    # impede que o prazo desta requisição cancele a gravação da anterior.
                    await asyncio.shield(pendente)
                return await self._memory.history(conversation_id)
        except TimeoutError:
            raise
        except Exception as exc:
            # Memória fora do ar não derruba o chat: segue sem histórico.
            log.warning("chat_memoria_indisponivel", exc_info=exc)
            return []

    async def _concluir_turno(
        self,
        turno: TurnoAberto,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
    ) -> None:
        """Estado final do turno na conversa. Falha aqui não muda a resposta ao cliente."""
        if self._conversas is None:
            return
        try:
            await self._conversas.concluir(
                conversa_id=turno.conversation_id,
                turno_id=turno.turno_id,
                estado=estado,
                erro_codigo=erro_codigo,
                resultado=resultado,
                request_id=turno.request_id,
            )
        except Exception as exc:
            log.error("chat_conversa_falhou", exc_info=exc)

    async def _reemitir(self, gravado: dict[str, Any]) -> AsyncIterator[AgentEvent]:
        try:
            resultado = AnswerResult.model_validate(gravado)
        except ValidationError:
            log.error("chat_resposta_gravada_invalida")
            yield ERRO_INTERNO
            return
        yield CitationsEvent(citations=resultado.citations)
        yield VerificationEvent(
            steps=resultado.verification,
            confidence=resultado.confidence,
            confidence_components=resultado.confidence_components,
        )
        if resultado.answer:
            yield TokenEvent(text=resultado.answer)
        yield DoneEvent(result=resultado)

    async def _depois(self, outcome: ChatOutcome) -> None:
        # A auditoria não entra na fila da memória: nenhuma leitura espera por ela.
        try:
            await self._audit.record(outcome)
        except Exception as exc:
            log.error("chat_auditoria_falhou", exc_info=exc)

    def _gravar_memoria(self, conversation_id: str, pergunta: str, result: AnswerResult) -> None:
        anterior = self._memoria_pendente.get(conversation_id)
        turnos = [
            Turn(role="user", content=pergunta),
            Turn(role="assistant", content=result.answer),
        ]

        async def gravar() -> None:
            if anterior is not None:
                await asyncio.gather(anterior, return_exceptions=True)  # ordem por conversa
            try:
                await self._memory.append(conversation_id, turnos)
            except Exception as exc:
                log.error("chat_memoria_falhou", exc_info=exc)

        task = self._spawn(gravar())
        self._memoria_pendente[conversation_id] = task

        def esquecer(feita: asyncio.Task[None]) -> None:
            if self._memoria_pendente.get(conversation_id) is feita:
                del self._memoria_pendente[conversation_id]

        task.add_done_callback(esquecer)

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    async def aclose(self, timeout_s: float = 5.0) -> None:
        """Espera a auditoria e a memória pendentes (shutdown)."""
        if self._background:
            await asyncio.wait(set(self._background), timeout=timeout_s)
