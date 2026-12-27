"""Serviço do chat: sanitização, sequência de eventos, prazo, cancelamento e pós-resposta."""

import asyncio
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from pydantic import SecretStr

from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
    ErrorEvent,
    StatusEvent,
    TitleEvent,
    TokenEvent,
    Turn,
)
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.chat_service import (
    ERRO_NAO_GRAVADA,
    ChatOutcome,
    ChatService,
    NoAudit,
    NoMemory,
)
from irpf_ai.core.security import (
    contem_cpf,
    pseudonimizar_cpf,
    pseudonimizar_normalizando,
    pseudonimizar_preservando,
    pseudonimizar_texto,
)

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


async def _coletar(
    servico: ChatService, pergunta: str = "quais ativos?", *, com_titulo: bool = False
) -> list[AgentEvent]:
    """Eventos do stream. Sem `com_titulo`, tira o `title` provisório que abre todo 1º turno
    (os testes daqui são de outros comportamentos; o título tem testes próprios)."""
    eventos = [
        e async for e in servico.stream(pergunta, conversation_id="conv-0001", request_id="req-1")
    ]
    await servico.aclose()
    return eventos if com_titulo else [e for e in eventos if not isinstance(e, TitleEvent)]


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
    assert (await anext(stream)).type == "title"  # o provisório abre o 1º turno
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


# ------------------------------------------------- revisão do Coruja no PR #43


class _FalhaAoFechar(_Agente):
    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        try:
            for evento in self.eventos:
                yield evento
        finally:
            msg = "limpeza quebrou"
            raise RuntimeError(msg)


@pytest.mark.parametrize(
    "final", [DONE, ErrorEvent(code="fora_do_ar", message="Indisponível.")], ids=["done", "error"]
)
async def test_falha_ao_fechar_o_agente_nao_gera_segundo_final(final: AgentEvent) -> None:
    auditoria = _Auditoria()

    eventos = await _coletar(_servico(_FalhaAoFechar([final]), auditoria=auditoria))

    assert eventos == [final]
    (registro,) = auditoria.registros
    if isinstance(final, DoneEvent):
        assert (registro.status, registro.result) == ("done", RESULTADO)
    else:
        assert (registro.status, registro.error_code) == ("error", "fora_do_ar")


async def test_cota_do_llm_vira_llm_indisponivel_sem_detalhe() -> None:
    from irpf_ai.llm.errors import LLMQuotaError

    class _SemCota:
        async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
            yield StatusEvent(stage="roteando")
            msg = "insufficient_quota: detalhe do provedor org-123"
            raise LLMQuotaError(msg)

    auditoria = _Auditoria()

    eventos = await _coletar(_servico(_SemCota(), auditoria=auditoria))

    assert eventos[-1] == ErrorEvent(code="llm_indisponivel", message=LLMQuotaError.user_message)
    assert "org-123" not in eventos[-1].model_dump_json()
    assert auditoria.registros[0].error_code == "llm_indisponivel"


async def test_envio_lento_seguido_de_evento_imediato_respeita_o_prazo() -> None:
    agente = _Agente([StatusEvent(stage="roteando"), DONE])  # sem espera: o done é imediato
    servico = _servico(agente, timeout_s=0.1)

    recebidos: list[AgentEvent] = []
    async for evento in servico.stream("p", conversation_id="conv-0001", request_id="req-1"):
        if isinstance(evento, TitleEvent):
            continue
        recebidos.append(evento)
        await asyncio.sleep(0.16)  # o "envio" do primeiro evento do agente passa do teto
    await servico.aclose()

    assert [e.type for e in recebidos] == ["status", "error"]
    assert recebidos[-1].code == "tempo_esgotado"  # type: ignore[union-attr]
    assert agente.emitidos == 1  # o agente não avançou depois do prazo


async def test_prazo_do_agente_conta_desde_a_entrada() -> None:
    class _MemoriaLenta(_Memoria):
        async def history(self, conversation_id: str) -> list[Turn]:
            await asyncio.sleep(0.05)
            return []

    agente = _Agente([DONE])
    servico = _servico(agente, memoria=_MemoriaLenta(), timeout_s=1.0)
    entrada = time.monotonic()

    await _coletar(servico)

    # agent_deadline_s = 0,8 s a partir da entrada, não depois do histórico.
    assert agente.requests[0].deadline <= entrada + 0.8 + 0.01


# ------------------------------------------------- revisão do Coruja no PR #49


class _MemoriaLentaNaPrimeira:
    """Memória em dicionário; a primeira gravação demora (como um Redis lento)."""

    def __init__(self, atraso_s: float) -> None:
        self.atraso_s = atraso_s
        self.dados: dict[str, list[Turn]] = {}
        self.gravacoes = 0

    async def history(self, conversation_id: str) -> list[Turn]:
        return list(self.dados.get(conversation_id, []))

    async def append(self, conversation_id: str, turns: Sequence[Turn]) -> None:
        self.gravacoes += 1
        if self.gravacoes == 1:
            await asyncio.sleep(self.atraso_s)
        self.dados.setdefault(conversation_id, []).extend(turns)


class _AuditoriaLenta(_Auditoria):
    async def record(self, outcome: ChatOutcome) -> None:
        await asyncio.sleep(1.0)
        await super().record(outcome)


async def _perguntar(servico: ChatService, pergunta: str, conversa: str) -> None:
    async for _ in servico.stream(pergunta, conversation_id=conversa, request_id=pergunta):
        pass


async def test_segunda_pergunta_espera_a_gravacao_da_primeira_e_mantem_a_ordem() -> None:
    agente = _Agente([DONE])
    memoria = _MemoriaLentaNaPrimeira(atraso_s=0.2)
    servico = _servico(agente, memoria=memoria, auditoria=_AuditoriaLenta(), timeout_s=2)

    await _perguntar(servico, "primeira", "conv-a")  # o done sai; a gravação fica pendente
    inicio = time.perf_counter()
    await _perguntar(servico, "segunda", "conv-a")
    espera = time.perf_counter() - inicio
    await servico.aclose()

    assert agente.requests[1].history == [
        Turn(role="user", content="primeira"),
        Turn(role="assistant", content=RESULTADO.answer),
    ]
    assert [t.content for t in memoria.dados["conv-a"] if t.role == "user"] == [
        "primeira",
        "segunda",
    ]
    assert espera < 0.9  # esperou a memória (0,2 s), não a auditoria (1 s)


async def test_gravacao_pendente_nao_bloqueia_outra_conversa() -> None:
    memoria = _MemoriaLentaNaPrimeira(atraso_s=0.5)
    servico = _servico(_Agente([DONE]), memoria=memoria, timeout_s=2)

    await _perguntar(servico, "primeira", "conv-a")
    inicio = time.perf_counter()
    await _perguntar(servico, "outra", "conv-b")
    assert time.perf_counter() - inicio < 0.2
    await servico.aclose()


async def test_gravacao_pendente_lenta_demais_estoura_o_prazo_sem_cancelar_a_gravacao() -> None:
    memoria = _MemoriaLentaNaPrimeira(atraso_s=0.5)
    servico = _servico(_Agente([DONE]), memoria=memoria, timeout_s=0.2)

    await _perguntar(servico, "primeira", "conv-a")
    eventos = [
        e async for e in servico.stream("segunda", conversation_id="conv-a", request_id="r2")
    ]
    await servico.aclose()

    assert eventos[-1].type == "error"
    assert eventos[-1].code == "tempo_esgotado"  # type: ignore[union-attr]
    assert memoria.dados["conv-a"][0].content == "primeira"  # a gravação não foi cancelada


# ------------------------------------------------- turnos gravados na conversa (#59)


class _Conversas:
    """Store de conversas falsa: registra o que o serviço concluiu.

    `resposta` simula a gravação da resposta (done): "ok", "falha" (exceção no banco) ou
    "substituida" (outra tentativa retomou o turno)."""

    def __init__(self, resposta: str = "ok") -> None:
        self.concluidos: list[tuple[str, str | None, bool]] = []
        self.tentativas: list[str] = []
        self.resposta = resposta

    async def abrir(self, **kwargs: Any) -> Any:
        from irpf_ai.db.conversas import Abertura

        return Abertura(
            numero=1,
            perguntas=[kwargs["pergunta"]],
            titulo="t",
            titulo_origem="provisorio",
            resultado=None,
            tentativa="tentativa-1",
        )

    async def concluir(self, **kwargs: Any) -> bool:
        self.tentativas.append(kwargs["tentativa"])
        if kwargs["resultado"] is not None and self.resposta == "falha":
            raise RuntimeError("insert do assistant falhou")
        if kwargs["resultado"] is not None and self.resposta == "substituida":
            return False
        self.concluidos.append(
            (kwargs["estado"], kwargs["erro_codigo"], kwargs["resultado"] is not None)
        )
        return True

    async def gravar_titulo(
        self, conversa_id: str, titulo: str, origem: str, *, turno: int, dono_id: str | None
    ) -> bool:
        return True


def _servico_com_conversas(
    agente: object, conversas: _Conversas, timeout_s: float = 5
) -> ChatService:
    return ChatService(
        agente,  # type: ignore[arg-type]
        sanitize=lambda texto: texto,
        memory=NoMemory(),
        audit=NoAudit(),
        timeout_s=timeout_s,
        agent_deadline_s=timeout_s * 0.8,
        conversas=conversas,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("eventos", "esperado"),
    [
        ([DONE], ("respondida", None, True)),
        ([ErrorEvent(code="fora_do_ar", message="x")], ("erro", "fora_do_ar", False)),
        ([StatusEvent(stage="roteando")], ("erro", "agente_sem_resposta", False)),
    ],
)
async def test_estado_final_do_turno_e_gravado_antes_do_evento_final(
    eventos: list[AgentEvent], esperado: tuple[str, str | None, bool]
) -> None:
    conversas = _Conversas()

    await _coletar(_servico_com_conversas(_Agente(eventos), conversas))

    assert conversas.concluidos == [esperado]


async def test_prazo_estourado_grava_erro_e_desconexao_grava_interrompida() -> None:
    conversas = _Conversas()
    await _coletar(_servico_com_conversas(_Agente([DONE], espera_s=5), conversas, timeout_s=0.1))
    assert conversas.concluidos == [("erro", "tempo_esgotado", False)]

    conversas = _Conversas()
    servico = _servico_com_conversas(
        _Agente([StatusEvent(stage="roteando"), DONE], espera_s=0.01), conversas
    )
    stream = servico.stream("p", conversation_id="c" * 32, request_id="r")
    await anext(stream)
    await stream.aclose()  # o cliente foi embora no meio
    await servico.aclose()
    assert conversas.concluidos == [("interrompida", None, False)]


@pytest.mark.parametrize(
    ("resposta", "concluidos"),
    [
        # Falha no banco: vira erro (melhor esforço) para o reenvio não dar 409.
        ("falha", [("erro", "resposta_nao_gravada", False)]),
        # Outra tentativa retomou o turno: esta não grava nada.
        ("substituida", []),
    ],
)
async def test_done_nao_gravado_vira_erro_recuperavel_sem_memoria(
    resposta: str, concluidos: list[tuple[str, str | None, bool]]
) -> None:
    conversas, memoria, auditoria = _Conversas(resposta), _Memoria(), _Auditoria()
    servico = ChatService(
        _Agente([DONE]),  # type: ignore[arg-type]
        sanitize=lambda texto: texto,
        memory=memoria,
        audit=auditoria,
        timeout_s=5,
        agent_deadline_s=4,
        conversas=conversas,  # type: ignore[arg-type]
    )

    eventos = await _coletar(servico)

    assert eventos == [ERRO_NAO_GRAVADA]  # um único final, e nunca o done
    assert conversas.concluidos == concluidos
    assert set(conversas.tentativas) == {"tentativa-1"}  # sempre a tentativa da abertura
    assert memoria.gravado == []  # memória só depois da conversa gravada
    assert [(r.status, r.error_code) for r in auditoria.registros] == [
        ("error", "resposta_nao_gravada")
    ]


# ------------------------------------------------- título da conversa (#60)


class _Titulador:
    def __init__(self, *, novo: str | None = "Ativos no exterior", espera_s: float = 0.0) -> None:
        self.novo = novo
        self.espera_s = espera_s
        self.gerados: list[tuple[list[str], str | None]] = []

    def provisorio(self, pergunta: str) -> Any:
        from irpf_ai.agents.titulo import Titulo

        return Titulo(texto="Título provisório", provisorio=True, origem="regra")

    async def gerar(self, perguntas: Sequence[str], atual: Any) -> Any:
        from irpf_ai.agents.titulo import Titulo

        self.gerados.append((list(perguntas), atual.texto if atual else None))
        await asyncio.sleep(self.espera_s)
        return Titulo(texto=self.novo, provisorio=False, origem="llm") if self.novo else None


class _ConversasComTitulo(_Conversas):
    def __init__(self, *, numero: int = 1, origem: str = "provisorio") -> None:
        super().__init__()
        self.numero, self.origem = numero, origem
        self.titulos: list[tuple[str, str]] = []

    async def abrir(self, **kwargs: Any) -> Any:
        from irpf_ai.db.conversas import Abertura

        return Abertura(
            numero=self.numero,
            perguntas=[f"p{i}" for i in range(1, self.numero)] + [kwargs["pergunta"]],
            titulo=kwargs["titulo_provisorio"] if self.numero == 1 else "Título atual",
            titulo_origem=self.origem,
            resultado=None,
        )

    async def gravar_titulo(
        self, conversa_id: str, titulo: str, origem: str, *, turno: int, dono_id: str | None
    ) -> bool:
        assert turno == self.numero  # a ordem da geração vai junto (item 7 do #82)
        self.titulos.append((titulo, origem))
        return True


def _servico_titulo(
    agente: object, conversas: _ConversasComTitulo, titulador: _Titulador
) -> ChatService:
    return ChatService(
        agente,  # type: ignore[arg-type]
        sanitize=lambda texto: texto,
        memory=NoMemory(),
        audit=NoAudit(),
        timeout_s=5,
        agent_deadline_s=4,
        conversas=conversas,  # type: ignore[arg-type]
        titulador=titulador,  # type: ignore[arg-type]
    )


def _titulos(eventos: list[AgentEvent]) -> list[tuple[str, bool]]:
    return [(e.title, e.provisional) for e in eventos if isinstance(e, TitleEvent)]


@pytest.mark.parametrize(
    "final", [DONE, ErrorEvent(code="fora_do_ar", message="x")], ids=["done", "error"]
)
async def test_primeiro_turno_abre_com_o_provisorio_e_definitivo_antes_do_final(
    final: AgentEvent,
) -> None:
    conversas, titulador = _ConversasComTitulo(), _Titulador()
    agente = _Agente([StatusEvent(stage="roteando"), final], espera_s=0.05)

    eventos = await _coletar(_servico_titulo(agente, conversas, titulador), com_titulo=True)

    assert isinstance(eventos[0], TitleEvent)
    assert (eventos[0].title, eventos[0].provisional, eventos[0].source) == (
        "Título provisório",
        True,
        "regra",
    )
    assert _titulos(eventos) == [("Título provisório", True), ("Ativos no exterior", False)]
    posicao_definitivo = next(
        i for i, e in enumerate(eventos) if isinstance(e, TitleEvent) and not e.provisional
    )
    assert posicao_definitivo == len(eventos) - 2  # logo antes do evento final, nunca depois
    assert conversas.titulos == [("Ativos no exterior", "automatico")]


async def test_definitivo_atrasado_so_e_gravado_depois_sem_evento() -> None:
    conversas, titulador = _ConversasComTitulo(), _Titulador(espera_s=0.2)

    eventos = await _coletar(
        _servico_titulo(_Agente([DONE]), conversas, titulador), com_titulo=True
    )

    assert _titulos(eventos) == [("Título provisório", True)]  # (c) acerto de cache: só ele
    assert conversas.titulos == [("Ativos no exterior", "automatico")]  # gravado no aclose


async def test_terceiro_turno_reavalia_e_none_nao_emite_nem_grava() -> None:
    conversas, titulador = _ConversasComTitulo(numero=3), _Titulador(novo=None)

    eventos = await _coletar(
        _servico_titulo(_Agente([DONE]), conversas, titulador), com_titulo=True
    )

    assert _titulos(eventos) == []
    assert titulador.gerados == [(["p1", "p2", "quais ativos?"], "Título atual")]
    assert conversas.titulos == []


async def test_segundo_turno_nao_gera_titulo() -> None:
    conversas, titulador = _ConversasComTitulo(numero=2, origem="automatico"), _Titulador()

    eventos = await _coletar(
        _servico_titulo(_Agente([DONE]), conversas, titulador), com_titulo=True
    )

    assert _titulos(eventos) == []
    assert titulador.gerados == []


async def test_titulo_provisorio_e_reavaliado_em_qualquer_turno() -> None:
    """#100: com o LLM fora (ou o disjuntor aberto) no 1º turno, o título ficou provisório; o
    chat volta a pedir no turno seguinte, e o definitivo sai quando o LLM voltar."""
    conversas, titulador = _ConversasComTitulo(numero=2, origem="provisorio"), _Titulador()

    eventos = await _coletar(
        _servico_titulo(_Agente([DONE], espera_s=0.05), conversas, titulador), com_titulo=True
    )

    assert titulador.gerados == [(["p1", "quais ativos?"], "Título atual")]
    assert _titulos(eventos) == [("Ativos no exterior", False)]
    assert conversas.titulos == [("Ativos no exterior", "automatico")]


async def test_titulo_manual_nunca_e_tocado() -> None:
    conversas, titulador = _ConversasComTitulo(numero=1, origem="manual"), _Titulador()

    eventos = await _coletar(
        _servico_titulo(_Agente([DONE]), conversas, titulador), com_titulo=True
    )

    assert _titulos(eventos) == []
    assert titulador.gerados == []


async def test_title_vindo_do_agente_e_descartado() -> None:
    falso = TitleEvent(title="do agente", provisional=False, source="llm")
    conversas = _ConversasComTitulo(numero=2)

    eventos = await _coletar(
        _servico_titulo(_Agente([falso, DONE]), conversas, _Titulador()), com_titulo=True
    )

    assert eventos == [DONE]


async def test_cliente_que_sai_no_titulo_definitivo_nao_perde_a_memoria() -> None:
    """Regressão da rodada 2 do #82: gravado no banco, o turno também entra na memória."""
    conversas, titulador, memoria = _ConversasComTitulo(), _Titulador(), _Memoria()
    servico = ChatService(
        _Agente([StatusEvent(stage="roteando"), DONE], espera_s=0.05),  # type: ignore[arg-type]
        sanitize=lambda texto: texto,
        memory=memoria,
        audit=NoAudit(),
        timeout_s=5,
        agent_deadline_s=4,
        conversas=conversas,  # type: ignore[arg-type]
        titulador=titulador,  # type: ignore[arg-type]
    )
    stream = servico.stream("quais ativos?", conversation_id="conv-0001", request_id="req-1")
    async for evento in stream:
        if isinstance(evento, TitleEvent) and not evento.provisional:
            break  # o cliente sai aqui, antes do done
    await stream.aclose()
    await servico.aclose()

    assert [c for c, _ in memoria.gravado] == ["conv-0001"]
    assert [t.role for t in memoria.gravado[0][1]] == ["user", "assistant"]


# ------------ #265 e #254: a pergunta gravada como veio; o agente, a memória e o titulador
# recebem a forma normalizada de antes, e o CPF de travessão também sai trocado.

CHAVE = SecretStr("chave-de-teste-com-32-caracteres-ou-mais")
TOKEN = f"<cpf:{pseudonimizar_cpf('52998224725', CHAVE)}>"


def _pergunta(separador: str) -> str:
    return f"Pelo art. 8º da Lei nº 9.250, o imóvel de 85 m² do CPF 529.982.247{separador}25 entra?"


class _ConversasQueGravam(_ConversasComTitulo):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.perguntas_gravadas: list[str] = []

    async def abrir(self, **kwargs: Any) -> Any:
        self.perguntas_gravadas.append(kwargs["pergunta"])
        return await super().abrir(**kwargs)


def _servico_real(
    agente: object,
    *,
    memoria: object | None = None,
    auditoria: object | None = None,
    conversas: object | None = None,
    titulador: object | None = None,
) -> ChatService:
    return ChatService(
        agente,  # type: ignore[arg-type]
        sanitize=lambda texto: pseudonimizar_normalizando(texto, CHAVE),
        sanitize_gravacao=lambda texto: pseudonimizar_preservando(texto, CHAVE),
        memory=memoria or NoMemory(),  # type: ignore[arg-type]
        audit=auditoria or NoAudit(),  # type: ignore[arg-type]
        timeout_s=5,
        agent_deadline_s=4,
        conversas=conversas,  # type: ignore[arg-type]
        titulador=titulador,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("separador", ["-", "\u2014"], ids=["hifen", "travessao"])
async def test_pergunta_gravada_como_veio_e_agente_na_forma_de_antes(separador: str) -> None:
    agente, memoria, auditoria = _Agente([DONE]), _Memoria(), _Auditoria()
    conversas = _ConversasQueGravam()
    pergunta = _pergunta(separador)

    await _coletar(
        _servico_real(agente, memoria=memoria, auditoria=auditoria, conversas=conversas), pergunta
    )

    gravada = f"Pelo art. 8º da Lei nº 9.250, o imóvel de 85 m² do CPF {TOKEN} entra?"
    normal = f"Pelo art. 8o da Lei no 9.250, o imóvel de 85 m2 do CPF {TOKEN} entra?"
    assert conversas.perguntas_gravadas == [gravada]
    assert auditoria.registros[0].question == gravada
    assert agente.requests[0].question == normal
    assert memoria.gravado[0][1][0].content == normal
    if separador == "-":
        # Byte a byte a entrada de antes (decisão do Maestro na #254, pedida pela #265).
        assert agente.requests[0].question == pseudonimizar_texto(pergunta, CHAVE)
    else:
        # O travessão ia em claro ao agente, à memória e ao banco: agora sai trocado.
        assert contem_cpf(pseudonimizar_texto(pergunta, CHAVE).replace("\u2014", "-"))


async def test_titulador_recebe_as_perguntas_normalizadas_e_o_titulo_sai_como_gravado() -> None:
    conversas = _ConversasQueGravam(numero=3)
    titulador = _Titulador(novo="Lei nº 9.250 e imóveis")

    eventos = await _coletar(
        _servico_real(_Agente([DONE], espera_s=0.05), conversas=conversas, titulador=titulador),
        _pergunta("-"),
        com_titulo=True,
    )

    normal = f"Pelo art. 8o da Lei no 9.250, o imóvel de 85 m2 do CPF {TOKEN} entra?"
    assert titulador.gerados == [(["p1", "p2", normal], "Título atual")]
    assert _titulos(eventos) == [("Lei nº 9.250 e imóveis", False)]  # ao vivo como relido
    assert conversas.titulos == [("Lei nº 9.250 e imóveis", "automatico")]


async def test_resposta_vai_a_memoria_com_o_cpf_trocado() -> None:
    """A memória do Redis é do caminho do chat (decisão do Maestro na #254): a resposta entra com
    o CPF trocado, e sem CPF entra como veio."""
    resultado = RESULTADO.model_copy(update={"answer": "O CPF 529.982.247\u201425 tem 1º item."})
    agente, memoria = _Agente([DoneEvent(result=resultado)]), _Memoria()

    await _coletar(_servico_real(agente, memoria=memoria), "quais ativos?")

    assert memoria.gravado[0][1][1].content == f"O CPF {TOKEN} tem 1º item."
