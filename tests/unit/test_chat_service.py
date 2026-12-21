"""Serviço do chat: sanitização, sequência de eventos, prazo, cancelamento e pós-resposta."""

import asyncio
from collections.abc import AsyncIterator, Sequence

import pytest

from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
    ErrorEvent,
    StatusEvent,
    TokenEvent,
    Turn,
)
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.chat_service import ChatOutcome, ChatService, NoAudit, NoMemory

RESULTADO = AnswerResult(
    answer="Existe 1 tipo de ativo.",
    claims=[
        ClaimOut(
            texto="Existe 1 tipo de ativo.",
            citacoes=["TipoItem:01-11"],
            natureza="fato_grafo",
            origem="codigo",
        )
    ],
    citations=[Citation(ref="TipoItem:01-11", label="TipoItem", status="aprovado")],
    confidence=1.0,
    agent_version="teste",
)
DONE = DoneEvent(result=RESULTADO)


class _Agente:
    """Agente roteirizado: emite os eventos, com espera opcional, e registra o que viu."""

    def __init__(self, eventos: Sequence[AgentEvent], *, espera_s: float = 0.0) -> None:
        self.eventos = list(eventos)
        self.espera_s = espera_s
        self.requests: list[AnswerRequest] = []
        self.cancelado = False
        self.fechado = False
        self.emitidos = 0

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.requests.append(request)
        try:
            for evento in self.eventos:
                if self.espera_s:
                    await asyncio.sleep(self.espera_s)
                self.emitidos += 1
                yield evento
        except asyncio.CancelledError:
            self.cancelado = True
            raise
        finally:
            self.fechado = True


class _Falha:
    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield StatusEvent(stage="roteando")
        msg = "detalhe interno com 529.982.247-25"
        raise RuntimeError(msg)


class _Memoria:
    def __init__(self, historico: list[Turn] | None = None, *, falha: bool = False) -> None:
        self.historico = historico or []
        self.falha = falha
        self.gravado: list[tuple[str, list[Turn]]] = []

    async def history(self, conversation_id: str) -> list[Turn]:
        if self.falha:
            raise ConnectionError
        return self.historico

    async def append(self, conversation_id: str, turns: Sequence[Turn]) -> None:
        self.gravado.append((conversation_id, list(turns)))


class _Auditoria:
    def __init__(self) -> None:
        self.registros: list[ChatOutcome] = []

    async def record(self, outcome: ChatOutcome) -> None:
        self.registros.append(outcome)


def _servico(
    agente: object,
    *,
    memoria: object | None = None,
    auditoria: object | None = None,
    timeout_s: float = 5.0,
) -> ChatService:
    return ChatService(
        agente,  # type: ignore[arg-type]
        sanitize=lambda texto: texto.replace("529.982.247-25", "<cpf:abc>"),
        memory=memoria or NoMemory(),  # type: ignore[arg-type]
        audit=auditoria or NoAudit(),  # type: ignore[arg-type]
        timeout_s=timeout_s,
        agent_deadline_s=timeout_s * 0.8,
    )


async def _coletar(servico: ChatService, pergunta: str = "quais ativos?") -> list[AgentEvent]:
    eventos = [
        e async for e in servico.stream(pergunta, conversation_id="conv-0001", request_id="req-1")
    ]
    await servico.aclose()
    return eventos


async def test_fluxo_feliz_repassa_os_eventos_e_grava_depois() -> None:
    agente = _Agente([StatusEvent(stage="roteando"), TokenEvent(text="Existe"), DONE])
    memoria, auditoria = _Memoria([Turn(role="user", content="antes")]), _Auditoria()

    eventos = await _coletar(_servico(agente, memoria=memoria, auditoria=auditoria))

    assert [e.type for e in eventos] == ["status", "token", "done"]
    assert agente.requests[0].history == [Turn(role="user", content="antes")]
    (registro,) = auditoria.registros
    assert (registro.status, registro.result) == ("done", RESULTADO)
    assert memoria.gravado == [
        (
            "conv-0001",
            [
                Turn(role="user", content="quais ativos?"),
                Turn(role="assistant", content=RESULTADO.answer),
            ],
        )
    ]


async def test_pergunta_e_sanitizada_antes_de_agente_memoria_e_auditoria() -> None:
    agente, memoria, auditoria = _Agente([DONE]), _Memoria(), _Auditoria()

    await _coletar(_servico(agente, memoria=memoria, auditoria=auditoria), "docs do 529.982.247-25")

    assert agente.requests[0].question == "docs do <cpf:abc>"
    assert auditoria.registros[0].question == "docs do <cpf:abc>"
    assert memoria.gravado[0][1][0].content == "docs do <cpf:abc>"


async def test_prazo_estourado_cancela_o_agente_e_emite_erro() -> None:
    agente, auditoria = _Agente([StatusEvent(stage="roteando"), DONE], espera_s=5), _Auditoria()

    eventos = await _coletar(_servico(agente, auditoria=auditoria, timeout_s=0.1))

    assert eventos == [
        ErrorEvent(code="tempo_esgotado", message="A resposta passou do tempo limite.")
    ]
    assert agente.cancelado
    assert auditoria.registros[0].status == "timeout"


async def test_agente_sem_evento_final_vira_erro() -> None:
    eventos = await _coletar(_servico(_Agente([StatusEvent(stage="roteando")])))
    assert isinstance(eventos[-1], ErrorEvent)
    assert eventos[-1].code == "agente_sem_resposta"


async def test_excecao_do_agente_vira_erro_sem_detalhe() -> None:
    auditoria = _Auditoria()

    eventos = await _coletar(_servico(_Falha(), auditoria=auditoria))

    assert eventos[-1] == ErrorEvent(code="erro_interno", message="Erro interno.")
    assert "529" not in eventos[-1].model_dump_json()
    assert auditoria.registros[0].error_code == "erro_interno"


async def test_nada_sai_depois_do_evento_final_e_o_agente_e_fechado() -> None:
    agente = _Agente([DONE, TokenEvent(text="depois do fim")])

    eventos = await _coletar(_servico(agente))

    assert eventos == [DONE]
    assert agente.emitidos == 1
    assert agente.fechado


async def test_evento_alterado_depois_de_criado_e_barrado() -> None:
    done = DoneEvent(result=RESULTADO.model_copy(deep=True))
    done.result.claims[0].citacoes.clear()  # mutação que o frozen não impede

    eventos = await _coletar(_servico(_Agente([done])))

    assert eventos[-1].type == "error"
    assert eventos[-1].code == "resposta_invalida"  # type: ignore[union-attr]


async def test_memoria_fora_do_ar_segue_sem_historico() -> None:
    agente = _Agente([DONE])

    eventos = await _coletar(_servico(agente, memoria=_Memoria(falha=True)))

    assert eventos == [DONE]
    assert agente.requests[0].history == []


async def test_desconexao_fecha_o_agente_e_registra() -> None:
    agente = _Agente([StatusEvent(stage="roteando"), DONE], espera_s=0.01)
    auditoria = _Auditoria()
    servico = _servico(agente, auditoria=auditoria)

    stream = servico.stream("pergunta", conversation_id="conv-0001", request_id="req-1")
    assert (await anext(stream)).type == "status"
    await stream.aclose()  # o cliente foi embora no meio
    await servico.aclose()

    assert agente.fechado
    assert agente.emitidos == 1
    assert auditoria.registros[0].status == "disconnected"


async def test_stub_passa_pelo_servico() -> None:
    eventos = await _coletar(_servico(StubAnswerAgent()))
    assert isinstance(eventos[-1], DoneEvent)
    assert eventos[-1].result.abstained


@pytest.mark.parametrize("falha", ["auditoria", "memoria"])
async def test_falha_no_pos_resposta_nao_afeta_o_cliente(falha: str) -> None:
    class _Quebrada(_Memoria, _Auditoria):
        def __init__(self) -> None:
            _Memoria.__init__(self)
            _Auditoria.__init__(self)

        async def append(self, conversation_id: str, turns: Sequence[Turn]) -> None:
            raise ConnectionError

        async def record(self, outcome: ChatOutcome) -> None:
            raise ConnectionError

    quebrada = _Quebrada()
    kwargs = {"auditoria": quebrada} if falha == "auditoria" else {"memoria": quebrada}

    eventos = await _coletar(_servico(_Agente([DONE]), **kwargs))  # type: ignore[arg-type]

    assert eventos == [DONE]
