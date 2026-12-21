import time
from typing import Any

import pytest
from pydantic import ValidationError

from irpf_ai.agents.contract import (
    AGENT_EVENT_ADAPTER,
    AgentEvent,
    AnswerAgent,
    AnswerRequest,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
    ErrorEvent,
    ModelUsage,
    QueryRun,
    Tabela,
    UsageSummary,
)
from irpf_ai.agents.stub import STUB_ANSWER, StubAnswerAgent

CITACAO = Citation(ref="TipoItem:01-11", label="TipoItem", status="aprovado", origem="manual")
CLAIM = ClaimOut(
    texto="Existe 1 tipo de ativo.",
    citacoes=["TipoItem:01-11"],
    natureza="fato_grafo",
    origem="codigo",
)


def _resultado(**campos: Any) -> AnswerResult:
    base: dict[str, Any] = {
        "answer": "Existe 1 tipo de ativo.",
        "claims": [CLAIM],
        "citations": [CITACAO],
        "confidence": 1.0,
        "agent_version": "teste",
    }
    return AnswerResult(**(base | campos))


def _request() -> AnswerRequest:
    return AnswerRequest(
        question="quais tipos de ativo existem?",
        request_id="req-1",
        deadline=time.monotonic() + 8,
    )


# ----------------------------------------------------------------- resultado


def test_resultado_valido_faz_ida_e_volta_em_json() -> None:
    resultado = _resultado(
        tables=[
            Tabela(
                titulo="Tipos de ativo",
                colunas=["tipo", "contribuintes"],
                linhas=[["01-11", "2"]],
                citacoes_por_linha=[["TipoItem:01-11"]],
            )
        ],
        usage=UsageSummary.of(
            [ModelUsage(model="m", calls=2, input_tokens=10, output_tokens=5, cost_usd=0.001)]
        ),
        cost_usd=0.001,
    )

    assert AnswerResult.model_validate_json(resultado.model_dump_json()) == resultado


def test_abstencao_exige_motivo_e_vice_versa() -> None:
    with pytest.raises(ValidationError, match="andar juntos"):
        _resultado(abstained=True)
    with pytest.raises(ValidationError, match="andar juntos"):
        _resultado(abstention_reason="sem_contexto")


def test_resposta_sem_abstencao_precisa_de_afirmacao() -> None:
    with pytest.raises(ValidationError, match="ao menos uma afirmação"):
        _resultado(claims=[])


def test_afirmacao_so_cita_refs_de_citations() -> None:
    fora = CLAIM.model_copy(update={"citacoes": ["TipoItem:99-99"]})
    with pytest.raises(ValidationError, match="ref ausente"):
        _resultado(claims=[fora])


def test_linha_de_tabela_so_cita_refs_de_citations() -> None:
    tabela = Tabela(titulo="t", colunas=["a"], linhas=[["1"]], citacoes_por_linha=[["Dossie:x"]])
    with pytest.raises(ValidationError, match="ref ausente"):
        _resultado(tables=[tabela])


@pytest.mark.parametrize(
    ("linhas", "citacoes", "erro"),
    [
        ([["1"]], [], "uma lista por linha"),
        ([["1", "2"]], [["Dossie:x"]], "número de colunas"),
        ([["1"]], [[]], "ao menos uma ref"),
    ],
)
def test_forma_da_tabela(linhas: list[list[str]], citacoes: list[list[str]], erro: str) -> None:
    with pytest.raises(ValidationError, match=erro):
        Tabela(titulo="t", colunas=["a"], linhas=linhas, citacoes_por_linha=citacoes)


def test_citacao_rejeitada_nao_existe() -> None:
    with pytest.raises(ValidationError):
        Citation(ref="Dispositivo:urn:x", label="Dispositivo", status="rejeitado")  # type: ignore[arg-type]


def test_totais_de_usage_conferem() -> None:
    modelos = [ModelUsage(model="a", calls=1, input_tokens=3), ModelUsage(model="b", calls=2)]
    assert UsageSummary.of(modelos).calls == 3
    with pytest.raises(ValidationError, match="não batem"):
        UsageSummary(by_model=modelos, calls=1)


def test_custo_desconhecido_nao_vira_zero() -> None:
    sem_preco = UsageSummary.of([ModelUsage(model="sem-preco", calls=1, input_tokens=5)])

    assert _resultado(usage=sem_preco, cost_usd=None).cost_usd is None
    with pytest.raises(ValidationError, match="não tem preço"):
        _resultado(usage=sem_preco, cost_usd=0.0)


def test_consulta_registra_filtros_e_derivacao_em_codigo() -> None:
    consulta = QueryRun(
        ref="Consulta:1",
        rota="ferramenta",
        ferramenta="documentos_exigidos",
        cypher="MATCH (t:TipoItem) RETURN t.codigo AS codigo",
        filtros={"termo_sem_acento": "imovel"},
        derivacao="casamento de termo sem acento em código",
        linhas=1,
        latency_ms=12.5,
    )

    resultado = _resultado(queries=[consulta])
    assert AnswerResult.model_validate_json(resultado.model_dump_json()) == resultado


def test_ref_precisa_ter_label_e_chave() -> None:
    with pytest.raises(ValidationError):
        Citation(ref="sem-label", label="x")


# ----------------------------------------------------------------- eventos


@pytest.mark.parametrize(
    "evento",
    [
        {"type": "status", "stage": "roteando"},
        {"type": "citations", "citations": [CITACAO.model_dump()]},
        {"type": "verification", "steps": [], "confidence": 0.5},
        {"type": "token", "text": "olá"},
        {"type": "done", "result": _resultado().model_dump()},
        {"type": "error", "code": "tempo_esgotado", "message": "Tempo esgotado."},
    ],
)
def test_evento_e_escolhido_pelo_type(evento: dict[str, Any]) -> None:
    parsed = AGENT_EVENT_ADAPTER.validate_python(evento)
    assert parsed.type == evento["type"]
    assert AGENT_EVENT_ADAPTER.validate_json(AGENT_EVENT_ADAPTER.dump_json(parsed)) == parsed


def test_codigo_de_erro_e_identificador() -> None:
    with pytest.raises(ValidationError):
        ErrorEvent(code="Erro com espaço", message="x")


# ----------------------------------------------------------------- stub


async def _eventos(agent: AnswerAgent) -> list[AgentEvent]:
    return [evento async for evento in agent.answer(_request())]


async def test_stub_segue_o_contrato_e_se_abstem() -> None:
    eventos = await _eventos(StubAnswerAgent())

    assert isinstance(eventos[-1], DoneEvent)
    assert sum(isinstance(e, DoneEvent | ErrorEvent) for e in eventos) == 1
    resultado = eventos[-1].result
    assert resultado.abstained
    assert resultado.abstention_reason == "sem_contexto"
    assert resultado.answer == STUB_ANSWER


async def test_stub_e_deterministico() -> None:
    assert await _eventos(StubAnswerAgent()) == await _eventos(StubAnswerAgent())
