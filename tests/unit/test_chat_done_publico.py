"""Contrato do `done` público do `/v1/chat` (#137): ao navegador, só o que a interface usa."""

import json
from collections.abc import AsyncIterator, Iterator
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.agents.contract import (
    AGENT_EVENT_ADAPTER,
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    Citation,
    CitationsEvent,
    ClaimOut,
    DoneEvent,
    ErrorEvent,
    FactsEvent,
    ModelUsage,
    QueryRun,
    StatusEvent,
    Tabela,
    TokenEvent,
    UsageSummary,
    VerificationEvent,
    VerificationStep,
)
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoConversas, NoMemory
from irpf_ai.api.perfil_publico import (
    DETALHE_IA_INDISPONIVEL,
    EVALS_TOKEN_HEADER,
    ResultadoPublico,
    TituloPublico,
    VerificacaoPublica,
    passo_publico,
)
from irpf_ai.core.config import Settings
from tests.conftest import TEST_ENV, liberar_sessao

# O que a interface usa. Mudar esta lista é decisão de contrato com o web, não um detalhe.
CAMPOS_PUBLICOS = {
    "answer", "claims", "citations", "tables", "verification", "confidence", "abstained",
    "abstention_reason",
}  # fmt: skip
CYPHER = "MATCH (t:TipoItem:Normativo) RETURN t.codigo AS codigo"
# Nenhum destes nomes pode aparecer em frame nenhum do stream público.
INTERNOS = (
    "cypher", "queries", "usage", "cost_usd", "prompt_versions", "latency_ms",
    "agent_version", "versao_carga", "confidence_components", "input_tokens", "modelo-interno",
)  # fmt: skip
TOKEN = "token-dos-evals-de-teste-com-32-caracteres"

COMPLETO = AnswerResult(
    answer="Existe 1 tipo de ativo.",
    claims=[
        ClaimOut(
            texto="Existe 1 tipo de ativo.",
            citacoes=["TipoItem:01-11", "Consulta:1"],
            natureza="fato_grafo",
            origem="codigo",
        )
    ],
    citations=[
        Citation(ref="Consulta:1", label="Consulta", props={"ferramenta": "tipos", "linhas": 1}),
        Citation(
            ref="TipoItem:01-11", label="TipoItem", status="aprovado", origem="manual", texto="x"
        ),
    ],
    tables=[
        Tabela(
            titulo="Tipos de ativo",
            colunas=["tipo"],
            linhas=[["01-11"]],
            citacoes_por_linha=[["TipoItem:01-11"]],
        )
    ],
    queries=[
        QueryRun(
            ref="Consulta:1",
            rota="ferramenta",
            ferramenta="tipos",
            cypher=CYPHER,
            linhas=1,
            latency_ms=12.5,
        )
    ],
    verification=[VerificationStep(camada=1, regra="citacao_existe", ok=True)],
    confidence=0.9,
    confidence_components={"citacoes": 1.0},
    route=["ferramenta"],
    usage=UsageSummary.of(
        [ModelUsage(model="modelo-interno", calls=1, input_tokens=10, cost_usd=0.002)]
    ),
    latency_ms={"roteador": 3.0, "total": 40.0},
    prompt_versions={"agente.roteador": "2"},
    versao_carga="carga-7",
    agent_version="agente-9",
)


class _Agente:
    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        # Todos os eventos que o agente emite, cada um com o que tem de interno (#162).
        yield StatusEvent(stage="roteando", route="ferramenta")
        yield CitationsEvent(citations=COMPLETO.citations)
        yield VerificationEvent(
            steps=COMPLETO.verification,
            confidence=COMPLETO.confidence,
            confidence_components={"citacoes": 1.0, "juiz": 0.8},
        )
        yield FactsEvent(claims=COMPLETO.claims, tables=COMPLETO.tables)
        yield TokenEvent(text=COMPLETO.answer)
        yield DoneEvent(result=COMPLETO)


def _cliente(settings: Settings) -> TestClient:
    app = create_app(
        settings,
        answer_agent=_Agente(),
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
        chat_conversas=NoConversas(),
    )
    return TestClient(liberar_sessao(app))


@pytest.fixture
def cliente(settings: Settings) -> Iterator[TestClient]:
    com_token = settings.model_copy(update={"evals_token": SecretStr(TOKEN)})
    with _cliente(com_token) as c:
        yield c


def _frames(corpo: str) -> list[dict[str, Any]]:
    return [json.loads(linha[len("data: ") :]) for linha in corpo.splitlines()
            if linha.startswith("data: ")]  # fmt: skip


def _perguntar(cliente: TestClient, **headers: str) -> tuple[str, dict[str, Any]]:
    resposta = cliente.post("/v1/chat", json={"question": "tipos de ativo?"}, headers=headers)
    assert resposta.status_code == 200
    final = _frames(resposta.text)[-1]
    assert final["type"] == "done"
    return resposta.text, final["result"]


def test_done_publico_so_tem_os_campos_da_interface(cliente: TestClient) -> None:
    corpo, resultado = _perguntar(cliente)

    assert set(resultado) == CAMPOS_PUBLICOS
    for interno in INTERNOS:
        assert interno not in corpo
    assert "MATCH" not in corpo


def test_done_publico_preserva_o_que_a_interface_mostra(cliente: TestClient) -> None:
    _, resultado = _perguntar(cliente)

    assert ResultadoPublico.model_validate(resultado) == ResultadoPublico.de(COMPLETO)
    assert resultado["citations"][0]["props"] == {"ferramenta": "tipos", "linhas": 1}
    assert (resultado["confidence"], resultado["abstained"]) == (0.9, False)


def test_token_dos_evals_libera_o_done_completo(cliente: TestClient) -> None:
    _, resultado = _perguntar(cliente, **{EVALS_TOKEN_HEADER: TOKEN})

    evento = AGENT_EVENT_ADAPTER.validate_python({"type": "done", "result": resultado})
    assert isinstance(evento, DoneEvent)
    assert evento.result == COMPLETO
    assert evento.result.queries[0].cypher == CYPHER


@pytest.mark.parametrize("enviado", ["", "token-errado", TOKEN[:-1], TOKEN + "x"])
def test_token_errado_fica_no_perfil_publico(cliente: TestClient, enviado: str) -> None:
    _, resultado = _perguntar(cliente, **{EVALS_TOKEN_HEADER: enviado})

    assert set(resultado) == CAMPOS_PUBLICOS


def test_sem_evals_token_no_ambiente_nenhum_header_libera(settings: Settings) -> None:
    assert settings.evals_token is None
    with _cliente(settings) as c:
        _, resultado = _perguntar(c, **{EVALS_TOKEN_HEADER: TOKEN})

    assert set(resultado) == CAMPOS_PUBLICOS


def test_perfil_publico_e_um_recorte_do_answer_result() -> None:
    assert set(ResultadoPublico.model_fields) == CAMPOS_PUBLICOS
    assert set(AnswerResult.model_fields) >= CAMPOS_PUBLICOS


def test_evals_token_curto_e_recusado() -> None:
    with pytest.raises(ValueError, match="32"):
        Settings(_env_file=None, **{**TEST_ENV, "evals_token": "curto"})  # type: ignore[arg-type]


# ------------------------------------------- todos os eventos do stream (#162)

# A lista permitida de cada evento público: o que a interface lê (web/src/lib/chat/eventos.ts).
CAMPOS_POR_EVENTO = {
    "status": {"type", "stage", "route"},
    "citations": {"type", "citations"},
    "verification": {"type", "steps", "confidence"},
    "facts": {"type", "claims", "tables"},
    "token": {"type", "text"},
    "title": {"type", "title", "provisional"},
    "done": {"type", "result"},
    "error": {"type", "code", "message"},
}


def _eventos(cliente: TestClient, **headers: str) -> tuple[str, list[dict[str, Any]]]:
    resposta = cliente.post("/v1/chat", json={"question": "tipos de ativo?"}, headers=headers)
    assert resposta.status_code == 200
    return resposta.text, _frames(resposta.text)


def test_todo_evento_publico_so_tem_os_campos_da_lista(cliente: TestClient) -> None:
    corpo, eventos = _eventos(cliente)

    assert [e["type"] for e in eventos] == [
        "title", "status", "citations", "verification", "facts", "token", "done",
    ]  # fmt: skip
    for evento in eventos:
        assert set(evento) == CAMPOS_POR_EVENTO[evento["type"]], evento["type"]
    assert "confidence_components" not in corpo
    assert '"source"' not in corpo
    assert set(eventos[-1]["result"]) == CAMPOS_PUBLICOS


def test_perfil_completo_dos_evals_mantem_os_componentes_da_confianca(cliente: TestClient) -> None:
    _, eventos = _eventos(cliente, **{EVALS_TOKEN_HEADER: TOKEN})

    [verificacao] = [e for e in eventos if e["type"] == "verification"]
    assert verificacao["confidence_components"] == {"citacoes": 1.0, "juiz": 0.8}
    [titulo] = [e for e in eventos if e["type"] == "title"]
    assert titulo["source"] == "regra"


def test_lista_cobre_todo_evento_do_contrato_e_os_que_passam_direto() -> None:
    """Evento novo no contrato, ou campo novo num evento que vai como está, faz este teste
    falhar: entrar no navegador é decisão de contrato com o web."""
    tipos = {m.model_fields["type"].default for m in get_args(get_args(AgentEvent)[0])}
    assert tipos == set(CAMPOS_POR_EVENTO)
    for modelo in (StatusEvent, CitationsEvent, FactsEvent, TokenEvent, ErrorEvent):
        assert set(modelo.model_fields) == CAMPOS_POR_EVENTO[modelo.model_fields["type"].default]
    assert set(VerificacaoPublica.model_fields) == CAMPOS_POR_EVENTO["verification"]
    assert set(TituloPublico.model_fields) == CAMPOS_POR_EVENTO["title"]


# ----------------------------------- passos legados com a classe do erro (#162)

LEGADO = "explicação omitida: serviço de IA indisponível (LLMQuotaError)"


@pytest.mark.parametrize(
    ("camada", "regra", "detalhe", "esperado"),
    [
        (2, "explicacao", LEGADO, DETALHE_IA_INDISPONIVEL),
        (2, "explicacao", DETALHE_IA_INDISPONIVEL, DETALHE_IA_INDISPONIVEL),
        (
            2,
            "explicacao",
            "explicação omitida: disjuntor aberto",
            "explicação omitida: disjuntor aberto",
        ),
        (2, "juiz", LEGADO, LEGADO),  # só o passo da explicação tem esse formato
        (1, "explicacao", LEGADO, LEGADO),
        (2, "explicacao", None, None),
    ],
)
def test_passo_publico_troca_so_o_detalhe_legado(
    camada: int, regra: str, detalhe: str | None, esperado: str | None
) -> None:
    passo = VerificationStep(camada=camada, regra=regra, ok=True, detalhe=detalhe)  # type: ignore[arg-type]

    assert passo_publico(passo).detalhe == esperado
    assert passo.detalhe == detalhe  # o original (gravado) não muda


def test_passo_legado_sai_neutro_nos_dois_eventos_e_completo_com_o_token(
    settings: Settings,
) -> None:
    passos = [VerificationStep(camada=2, regra="explicacao", ok=True, detalhe=LEGADO)]
    legado = COMPLETO.model_copy(update={"verification": passos})

    class _Legado:
        async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
            yield VerificationEvent(steps=passos, confidence=0.9)
            yield DoneEvent(result=legado)

    com_token = settings.model_copy(update={"evals_token": SecretStr(TOKEN)})
    app = create_app(com_token, answer_agent=_Legado(), chat_memory=NoMemory(),
                     chat_audit=NoAudit(), chat_conversas=NoConversas())  # fmt: skip
    with TestClient(liberar_sessao(app)) as c:
        publico, completo = (
            _frames(c.post("/v1/chat", json={"question": "x"}, headers=h).text)
            for h in ({}, {EVALS_TOKEN_HEADER: TOKEN})
        )

    for frames, detalhe in ((publico, DETALHE_IA_INDISPONIVEL), (completo, LEGADO)):
        [verificacao] = [f for f in frames if f["type"] == "verification"]
        [done] = [f for f in frames if f["type"] == "done"]
        assert [p["detalhe"] for p in verificacao["steps"]] == [detalhe]
        assert [p["detalhe"] for p in done["result"]["verification"]] == [detalhe]
