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
    TitleEvent,
    TokenEvent,
    Turn,
    VerificationEvent,
)
from irpf_ai.agents.titulo import Titulo
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import id_opaco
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
# A resposta veio, mas não foi gravada na conversa: o cliente reenvia o mesmo turno_id.
ERRO_NAO_GRAVADA = ErrorEvent(
    code="resposta_nao_gravada", message="A resposta não foi salva. Tente de novo."
)
# Critério herdado do #32: conta do provedor sem crédito tem código e mensagem próprios.
ERRO_LLM_INDISPONIVEL = ErrorEvent(code="llm_indisponivel", message=LLMQuotaError.user_message)


class ConversationMemory(Protocol):
    """`chave`: o dono e a conversa (`TurnoAberto.chave_da_memoria`)."""

    async def history(self, chave: str) -> list[Turn]: ...

    async def append(self, chave: str, turns: Sequence[Turn]) -> None: ...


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
        exigir_turno_inicial: bool = False,
        dono_id: str | None = None,
    ) -> Abertura: ...

    async def concluir(
        self,
        *,
        conversa_id: str,
        turno_id: str,
        tentativa: str,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
        request_id: str,
    ) -> bool:
        """True se gravou; False se a tentativa não é mais a corrente (nada gravado)."""
        ...

    async def gravar_titulo(
        self,
        conversa_id: str,
        titulo: str,
        origem: str,
        *,
        turno: int,
        dono_id: str | None = None,
    ) -> bool: ...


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
        exigir_turno_inicial: bool = False,
        dono_id: str | None = None,
    ) -> Abertura:
        return Abertura(
            numero=1,
            perguntas=[pergunta],
            titulo=titulo_provisorio,
            titulo_origem="provisorio",
            resultado=None,
            tentativa=SEM_GRAVACAO,
        )

    async def concluir(
        self,
        *,
        conversa_id: str,
        turno_id: str,
        tentativa: str,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
        request_id: str,
    ) -> bool:
        return True

    async def gravar_titulo(
        self,
        conversa_id: str,
        titulo: str,
        origem: str,
        *,
        turno: int,
        dono_id: str | None = None,
    ) -> bool:
        return False


SEM_GRAVACAO = "sem-gravacao"  # tentativa dos turnos que não vão ao banco


class Titulador(Protocol):
    """Título da conversa (#60). Ver `irpf_ai.agents.titulo.TituladorAgente`."""

    def provisorio(self, pergunta: str) -> Titulo: ...

    async def gerar(self, perguntas: Sequence[str], atual: Titulo | None) -> Titulo | None: ...


# Turnos em que o título é (re)avaliado: o 1º e o 3º (se o assunto mudou). Nunca com manual.
TURNOS_DE_TITULO = frozenset({1, 3})


@dataclass(frozen=True, slots=True)
class TurnoAberto:
    """Um turno pronto para o stream: pergunta sanitizada, prazos e o que o banco sabe dele.

    `pergunta` é a forma normalizada, a de sempre (agente, memória, título); `pergunta_gravada`
    é como veio, só com o CPF trocado (conversa e auditoria, #265)."""

    conversation_id: str
    request_id: str
    turno_id: str
    pergunta: str
    pergunta_gravada: str
    abertura: Abertura
    inicio: float  # perf_counter da entrada
    limite: float  # loop.time() do teto total
    deadline_agente: float  # time.monotonic() do orçamento do agente
    dono_id: str | None = None  # a conta (None: o playground)

    @property
    def chave_da_memoria(self) -> str:
        """A memória é da conversa DESTE dono: o id é escolhido pelo cliente e pode ser reusado
        por outra conta depois que a conversa excluída é apagada, com a memória ainda viva no
        Redis (rodada 1 do Lince no #317)."""
        if self.dono_id is None:
            return self.conversation_id
        return f"{self.dono_id}:{self.conversation_id}"


def titulo_inicial(pergunta: str, limite: int = 57) -> str:
    """Começo da pergunta, cortado em palavra inteira (cabe nos 60 caracteres do Titulo).

    Usado só quando não há Titulador (o #60 dá um título melhor)."""
    texto = " ".join(pergunta.split())
    if len(texto) <= limite:
        return texto or "Nova conversa"
    corte = texto[:limite].rsplit(" ", 1)[0] or texto[:limite]
    return corte + "..."


class NoMemory:
    """Sem memória: toda pergunta é a primeira da conversa."""

    async def history(self, chave: str) -> list[Turn]:
        return []

    async def append(self, chave: str, turns: Sequence[Turn]) -> None:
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
        titulador: Titulador | None = None,
        sanitize_gravacao: Sanitizer | None = None,
    ) -> None:
        """`sanitize` dá a forma normalizada, que o agente, a memória e o titulador recebem;
        `sanitize_gravacao`, a forma gravada na conversa e na auditoria e emitida no título
        (sem ela, a mesma)."""
        self._agent = agent
        self._titulador = titulador
        self._sanitize = sanitize
        self._gravacao = sanitize_gravacao or sanitize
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
        exigir_turno_inicial: bool = False,
        dono_id: str | None = None,
    ) -> TurnoAberto:
        """Sanitiza a pergunta e abre o turno na conversa de `dono_id`, antes do stream (None: o
        playground, que não tem conta).

        Levanta ConversaNaoEncontradaError (conversation_id inexistente, excluída ou de outro
        dono),
        TurnoEmAndamentoError (o mesmo turno_id ainda em andamento noutro stream) e, com
        `exigir_turno_inicial` (id gerado pelo cliente, #141), ConversaExistenteError.
        """
        # Os dois prazos contam da entrada: o do agente (menor) nunca passa do teto total.
        inicio = time.perf_counter()
        limite = asyncio.get_running_loop().time() + self._timeout_s
        deadline_agente = time.monotonic() + self._agent_deadline_s
        pergunta = self._sanitize(question)
        gravada = self._gravacao(question)
        turno = turno_id or id_opaco()
        if self._conversas is None:
            abertura = Abertura(
                numero=1,
                perguntas=[pergunta],
                titulo=self._titulo_provisorio(pergunta),
                titulo_origem="provisorio",
                resultado=None,
                tentativa=SEM_GRAVACAO,
            )
        else:
            abertura = await self._conversas.abrir(
                conversa_id=conversation_id,
                nova=nova,
                turno_id=turno,
                pergunta=gravada,
                request_id=request_id,
                titulo_provisorio=self._titulo_provisorio(pergunta),
                exigir_turno_inicial=exigir_turno_inicial,
                dono_id=dono_id,
            )
        return TurnoAberto(
            conversation_id=conversation_id,
            request_id=request_id,
            turno_id=turno,
            pergunta=pergunta,
            pergunta_gravada=gravada,
            abertura=abertura,
            inicio=inicio,
            limite=limite,
            deadline_agente=deadline_agente,
            dono_id=dono_id,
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
        titulo: asyncio.Task[Titulo | None] | None = None

        def concluir() -> None:
            if titulo is not None:
                # O definitivo não ficou pronto antes do final: grava quando ficar, sem evento.
                self._spawn(self._gravar_titulo_depois(turno, titulo))
            resultado = final.result if isinstance(final, DoneEvent) else None
            outcome = ChatOutcome(
                request_id=request_id,
                conversation_id=conversation_id,
                question=turno.pergunta_gravada,
                status=status,
                error_code=final.code if isinstance(final, ErrorEvent) else None,
                result=resultado,
                latency_ms=round((time.perf_counter() - inicio) * 1000, 2),
            )
            self._spawn(self._depois(outcome))

        try:
            abertura = turno.abertura
            if abertura.titulo_origem != "manual":
                if abertura.numero == 1:
                    # Primeiro evento do 1º turno: o provisório, antes de qualquer coisa do agente.
                    yield TitleEvent(title=abertura.titulo, provisional=True, source="regra")
                # Título ainda provisório (LLM fora ou disjuntor aberto, #100) é reavaliado em
                # qualquer turno: o definitivo sai assim que o LLM voltar.
                reavaliar = abertura.titulo_origem == "provisorio"
                if self._titulador is not None and (
                    abertura.numero in TURNOS_DE_TITULO or reavaliar
                ):
                    titulo = asyncio.ensure_future(self._gerar_titulo(turno))
            history = await self._history(turno.chave_da_memoria, limite)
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
                    if isinstance(evento, TitleEvent):
                        continue  # título é do ChatService, nunca do agente
                    if isinstance(evento, DoneEvent | ErrorEvent):
                        # Gravado na conversa ANTES de emitir; um done que não foi gravado
                        # vira um erro recuperável (o cliente reenvia o mesmo turno_id).
                        evento = await self._gravar_final(turno, evento)
                        # Estado final fixado logo após a gravação: nada depois o substitui.
                        final = evento
                        status = "done" if isinstance(evento, DoneEvent) else "error"
                        if isinstance(evento, DoneEvent):
                            # Memória agendada já aqui, antes do título e do `done`: o turno
                            # gravado entra nela mesmo se o cliente sair no `title`, e a
                            # próxima pergunta desta conversa encontra a gravação pendente.
                            self._gravar_memoria(turno.chave_da_memoria, pergunta, evento.result)
                        if (pronto := await self._titulo_pronto(turno, titulo)) is not None:
                            yield pronto
                        titulo = None
                    yield evento
            finally:
                await _fechar_agente(eventos)
            if final is None:
                final = ERRO_SEM_RESPOSTA
                await self._concluir_turno(turno, "erro", final.code, None)
                if (pronto := await self._titulo_pronto(turno, titulo)) is not None:
                    yield pronto
                titulo = None
                yield final
        except (asyncio.CancelledError, GeneratorExit):
            status = "disconnected"  # cliente saiu (ou o servidor está encerrando)
            if final is None:
                self._spawn(self._interromper(turno))
            raise
        except Exception as exc:
            if final is not None:
                # O evento final já saiu: nunca há um segundo final; a falha só é registrada.
                log.error("chat_falha_depois_do_final", exc_info=exc)
            else:
                final = _erro_publico(exc)
                status = "timeout" if final is ERRO_TEMPO else "error"
                await self._concluir_turno(turno, "erro", final.code, None)
                if (pronto := await self._titulo_pronto(turno, titulo)) is not None:
                    yield pronto
                titulo = None
                yield final
        finally:
            concluir()

    async def _history(self, chave: str, limite: float) -> list[Turn]:
        pendente = self._memoria_pendente.get(chave)
        try:
            async with asyncio.timeout_at(limite):
                if pendente is not None:
                    # O turno anterior desta conversa entra antes da leitura. O shield
                    # impede que o prazo desta requisição cancele a gravação da anterior.
                    await asyncio.shield(pendente)
                return await self._memory.history(chave)
        except TimeoutError:
            raise
        except Exception as exc:
            # Memória fora do ar não derruba o chat: segue sem histórico.
            log.warning("chat_memoria_indisponivel", exc_info=exc)
            return []

    def _titulo_provisorio(self, pergunta: str) -> str:
        if self._titulador is None:
            return titulo_inicial(pergunta)
        try:
            return self._titulador.provisorio(pergunta).texto
        except Exception as exc:
            log.warning("chat_titulo_provisorio_falhou", exc_info=exc)
            return titulo_inicial(pergunta)

    async def _gerar_titulo(self, turno: TurnoAberto) -> Titulo | None:
        assert self._titulador is not None  # noqa: S101  # só é agendado com titulador
        abertura = turno.abertura
        provisorio = abertura.titulo_origem == "provisorio"
        try:
            atual = Titulo(
                texto=abertura.titulo[:60],
                provisorio=provisorio,
                origem="regra" if provisorio else "llm",
            )
            # As perguntas relidas do banco voltam à forma normalizada: a entrada do titulador
            # (e a chave do cache do LLM) é a de antes da #265, byte a byte.
            perguntas = [self._sanitize(p) for p in abertura.perguntas]
            return await self._titulador.gerar(perguntas, atual)
        except Exception as exc:
            # Sem título novo (LLM fora, sem crédito, prazo): fica o que está.
            log.warning("chat_titulo_falhou", exc_info=exc)
            return None

    async def _titulo_pronto(
        self, turno: TurnoAberto, tarefa: asyncio.Task[Titulo | None] | None
    ) -> TitleEvent | None:
        """O definitivo, se já ficou pronto: grava e devolve o evento (antes do final)."""
        if tarefa is None or not tarefa.done() or tarefa.cancelled():
            if tarefa is not None and not tarefa.done():
                self._spawn(self._gravar_titulo_depois(turno, tarefa))
            return None
        novo = tarefa.result()
        if novo is None or not await self._gravar_titulo(turno, novo):
            return None
        # Ao vivo, o título sai na forma gravada: o relido é igual (#265).
        return TitleEvent(title=self._gravacao(novo.texto), provisional=False, source="llm")

    async def _gravar_titulo_depois(
        self, turno: TurnoAberto, tarefa: asyncio.Task[Titulo | None]
    ) -> None:
        novo = await tarefa
        if novo is not None:
            await self._gravar_titulo(turno, novo)

    async def _gravar_titulo(self, turno: TurnoAberto, novo: Titulo) -> bool:
        if self._conversas is None:
            return True
        try:
            return await self._conversas.gravar_titulo(
                turno.conversation_id,
                novo.texto,
                "automatico",
                turno=turno.abertura.numero,
                dono_id=turno.dono_id,
            )
        except Exception as exc:
            log.error("chat_titulo_nao_gravado", exc_info=exc)
            return False

    async def _gravar_final(self, turno: TurnoAberto, evento: AgentEvent) -> AgentEvent:
        """Grava o estado final do turno e devolve o evento final que o cliente recebe.

        Um `done` só sai se a resposta foi gravada pela tentativa corrente. Se a gravação
        falhou, o turno vira `erro` (melhor esforço, para o reenvio não dar 409) e sai um
        erro recuperável; se outra tentativa retomou o turno, nada é gravado por esta.
        """
        if not isinstance(evento, DoneEvent):
            code = evento.code if isinstance(evento, ErrorEvent) else None
            await self._concluir_turno(turno, "erro", code, None)
            return evento
        gravado = await self._concluir_turno(turno, "respondida", None, evento.result)
        if gravado == "ok":
            return evento
        log.error("chat_resposta_nao_gravada", motivo=gravado)
        if gravado == "falhou":
            await self._concluir_turno(turno, "erro", ERRO_NAO_GRAVADA.code, None)
        return ERRO_NAO_GRAVADA

    async def _interromper(self, turno: TurnoAberto) -> None:
        await self._concluir_turno(turno, "interrompida", None, None)

    async def _concluir_turno(
        self,
        turno: TurnoAberto,
        estado: str,
        erro_codigo: str | None,
        resultado: AnswerResult | None,
    ) -> Literal["ok", "substituida", "falhou"]:
        """Estado final do turno na conversa, só pela tentativa corrente. Não levanta."""
        if self._conversas is None:
            return "ok"
        try:
            gravou = await self._conversas.concluir(
                conversa_id=turno.conversation_id,
                turno_id=turno.turno_id,
                tentativa=turno.abertura.tentativa or "",
                estado=estado,
                erro_codigo=erro_codigo,
                resultado=resultado,
                request_id=turno.request_id,
            )
        except Exception as exc:
            log.error("chat_conversa_falhou", exc_info=exc)
            return "falhou"
        return "ok" if gravou else "substituida"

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

    def _gravar_memoria(self, chave: str, pergunta: str, result: AnswerResult) -> None:
        anterior = self._memoria_pendente.get(chave)
        # A resposta entra com o CPF trocado como na conversa gravada (#254): sem CPF, como veio,
        # byte a byte a de antes.
        turnos = [
            Turn(role="user", content=pergunta),
            Turn(role="assistant", content=self._gravacao(result.answer)),
        ]

        async def gravar() -> None:
            if anterior is not None:
                await asyncio.gather(anterior, return_exceptions=True)  # ordem por conversa
            try:
                await self._memory.append(chave, turnos)
            except Exception as exc:
                log.error("chat_memoria_falhou", exc_info=exc)

        task = self._spawn(gravar())
        self._memoria_pendente[chave] = task

        def esquecer(feita: asyncio.Task[None]) -> None:
            if self._memoria_pendente.get(chave) is feita:
                del self._memoria_pendente[chave]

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
