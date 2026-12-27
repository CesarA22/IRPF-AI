import math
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
    CacheInfo,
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
    )

    assert AnswerResult.model_validate_json(resultado.model_dump_json()) == resultado
    assert resultado.cost_usd == 0.001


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


CONSULTA_1 = QueryRun(
    ref="Consulta:1",
    rota="ferramenta",
    ferramenta="tipos_de_ativo_e_contribuintes",
    cypher="MATCH (t:TipoItem) RETURN t.codigo AS codigo",
    linhas=1,
    latency_ms=10.0,
)
CITACAO_CONSULTA = Citation(ref="Consulta:1", label="Consulta")


# --- totais e custo derivados da soma por modelo (item 4 do Coruja)


def test_totais_sao_derivados_da_soma_por_modelo() -> None:
    modelos = [ModelUsage(model="a", calls=1, input_tokens=3), ModelUsage(model="b", calls=2)]
    resumo = UsageSummary.of(modelos)

    assert (resumo.calls, resumo.input_tokens) == (3, 3)
    dumped = resumo.model_dump()
    assert dumped["calls"] == 3  # o total sai no JSON
    assert UsageSummary.model_validate(dumped) == resumo  # e a releitura confere


def test_total_informado_a_parte_e_recusado_se_nao_bater() -> None:
    modelos = [ModelUsage(model="a", calls=1, cost_usd=0.25)]
    with pytest.raises(ValidationError, match="calls é derivado"):
        UsageSummary.model_validate({"by_model": modelos, "calls": 7})
    with pytest.raises(ValidationError, match="cost_usd é derivado"):
        UsageSummary.model_validate({"by_model": modelos, "cost_usd": 0.0})
    with pytest.raises(ValidationError):
        _resultado(cost_usd=0.0)  # custo nunca é informado no resultado


@pytest.mark.parametrize(
    ("modelos", "custo"),
    [
        ([], 0.0),  # sem consumo
        ([ModelUsage(model="a", calls=1, cost_usd=0.25)], 0.25),  # custo conhecido
        (
            [ModelUsage(model="a", calls=1, cost_usd=0.25), ModelUsage(model="sem", calls=1)],
            None,  # mistura com modelo sem preço: desconhecido, nunca zero
        ),
    ],
)
def test_custo_total(modelos: list[ModelUsage], custo: float | None) -> None:
    resultado = _resultado(usage=UsageSummary.of(modelos))

    assert resultado.cost_usd == custo
    relido = AnswerResult.model_validate_json(resultado.model_dump_json())
    assert relido.cost_usd == custo


# --- refs resolvíveis no próprio resultado (item 3 do Coruja)


def test_ref_precisa_comecar_pelo_label() -> None:
    with pytest.raises(ValidationError, match="começar pelo label"):
        Citation(ref="TipoItem:teste", label="Dossie")


def test_consulta_nao_tem_status() -> None:
    with pytest.raises(ValidationError, match="status de aprovação"):
        Citation(ref="Consulta:1", label="Consulta", status="aprovado")


def test_query_run_so_com_ref_de_consulta() -> None:
    with pytest.raises(ValidationError):
        CONSULTA_1.model_validate(CONSULTA_1.model_dump() | {"ref": "TipoItem:01-11"})


def test_consulta_citada_precisa_de_execucao() -> None:
    claim = CLAIM.model_copy(update={"citacoes": ["Consulta:1"]})
    tabela = Tabela(titulo="t", colunas=["a"], linhas=[["1"]], citacoes_por_linha=[["Consulta:1"]])
    base = {"citations": [CITACAO, CITACAO_CONSULTA]}

    for extra in ({"claims": [claim]}, {"tables": [tabela]}):
        with pytest.raises(ValidationError, match="sem execução"):
            _resultado(**base, **extra)  # órfã: citada sem QueryRun
        assert _resultado(**base, **extra, queries=[CONSULTA_1]).citations[1].ref == "Consulta:1"


def test_refs_repetidas_sao_ambiguas() -> None:
    with pytest.raises(ValidationError, match="ambíguas"):
        _resultado(citations=[CITACAO, CITACAO])
    with pytest.raises(ValidationError, match="ambíguas"):
        _resultado(citations=[CITACAO, CITACAO_CONSULTA], queries=[CONSULTA_1, CONSULTA_1])


# --- cache (item 5 do Coruja)


def test_acerto_de_cache_exige_origem() -> None:
    with pytest.raises(ValidationError, match="origin_request_id"):
        CacheInfo(hit=True)
    with pytest.raises(ValidationError, match="origin_request_id"):
        CacheInfo(origin_request_id="req-0")
    with pytest.raises(ValidationError):
        CacheInfo(hit=True, origin_request_id="")
    acerto = _resultado(cache=CacheInfo(hit=True, origin_request_id="req-0"))
    assert acerto.cache.origin_request_id == "req-0"


def test_abstencao_nunca_e_acerto_de_cache() -> None:
    with pytest.raises(ValidationError, match="não pode ser acerto de cache"):
        _resultado(
            claims=[],
            abstained=True,
            abstention_reason="sem_contexto",
            cache=CacheInfo(hit=True, origin_request_id="req-0"),
        )


# --- números não finitos (item 2 do Coruja)


@pytest.mark.parametrize(
    "campos",
    [
        {"latency_ms": {"total": math.inf}},
        {"confidence_components": {"c0.s": math.nan}},
        {"citations": [CITACAO.model_copy(update={"props": {"valor": math.nan}}).model_dump()]},
        {
            "citations": [CITACAO, CITACAO_CONSULTA],
            "queries": [CONSULTA_1.model_dump() | {"params": {"limite": [math.inf]}}],
        },
    ],
)
def test_numero_nao_finito_e_recusado(campos: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _resultado(**campos)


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
        {"type": "facts", "claims": [CLAIM.model_dump()]},
        {"type": "token", "text": "olá"},
        {"type": "done", "result": _resultado().model_dump()},
        {"type": "error", "code": "tempo_esgotado", "message": "Tempo esgotado."},
    ],
)
def test_evento_e_escolhido_pelo_type(evento: dict[str, Any]) -> None:
    parsed = AGENT_EVENT_ADAPTER.validate_python(evento)
    assert parsed.type == evento["type"]
    assert AGENT_EVENT_ADAPTER.validate_json(AGENT_EVENT_ADAPTER.dump_json(parsed)) == parsed


@pytest.mark.parametrize(
    "claims",
    [
        [],
        [CLAIM.model_copy(update={"origem": "llm"})],
        [CLAIM, CLAIM.model_copy(update={"origem": "llm"})],
    ],
)
def test_facts_so_leva_afirmacao_do_codigo(claims: list[ClaimOut]) -> None:
    """O que sai antes da explicação é só o que o código escreveu, e nunca vazio (#198)."""
    with pytest.raises(ValidationError):
        AGENT_EVENT_ADAPTER.validate_python(
            {"type": "facts", "claims": [c.model_dump() for c in claims]}
        )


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
