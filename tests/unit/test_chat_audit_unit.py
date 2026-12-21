from irpf_ai.agents.contract import (
    AnswerResult,
    Citation,
    ClaimOut,
    ModelUsage,
    UsageSummary,
)
from irpf_ai.api.chat_service import ChatOutcome
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.db.audit import audit_row

CHAVE_TESTE = "chave-de-teste-com-pelo-menos-32-caracteres"
CPF = "529.982.247-25"


def _sanitize(texto: str) -> str:
    from pydantic import SecretStr

    return pseudonimizar_texto(texto, SecretStr(CHAVE_TESTE))


def _outcome(**campos: object) -> ChatOutcome:
    base: dict[str, object] = {
        "request_id": "req-1",
        "conversation_id": "c" * 32,
        "question": "documentos do <cpf:abc>",
        "status": "error",
        "error_code": "tempo_esgotado",
        "result": None,
        "latency_ms": 10.5,
    }
    return ChatOutcome(**(base | campos))  # type: ignore[arg-type]


def test_linha_de_erro_sem_resultado() -> None:
    linha = audit_row(_outcome(), _sanitize)

    assert linha["status"] == "error"
    assert linha["error_code"] == "tempo_esgotado"
    assert linha["route"] == []
    assert "result" not in linha


def test_linha_de_resposta_leva_o_resultado_inteiro() -> None:
    resultado = AnswerResult(
        answer="Não sei.",
        confidence=0.0,
        agent_version="stub-0",
        abstained=True,
        abstention_reason="sem_contexto",
        prompt_versions={"agente.gerador": "1"},
        usage=UsageSummary.of([ModelUsage(model="m", calls=1, cost_usd=0.25)]),
    )

    linha = audit_row(_outcome(status="done", error_code=None, result=resultado), _sanitize)

    assert linha["abstention_reason"] == "sem_contexto"
    assert linha["cost_usd"] == 0.25
    assert linha["prompt_versions"] == {"agente.gerador": "1"}
    assert AnswerResult.model_validate(linha["result"]) == resultado


def test_cpf_que_escapou_do_agente_nao_vai_para_a_auditoria_e_cnpj_fica() -> None:
    cnpj_ref = "PessoaJuridica:11222333000181"
    resultado = AnswerResult(
        answer=f"O dependente {CPF} aparece no informe.",
        claims=[
            ClaimOut(
                texto=f"Dependente {CPF}.",
                citacoes=[cnpj_ref],
                natureza="fato_grafo",
                origem="llm",
            )
        ],
        citations=[Citation(ref=cnpj_ref, label="PessoaJuridica", texto=f"titular {CPF}")],
        confidence=0.9,
        agent_version="teste",
    )

    linha = audit_row(_outcome(status="done", error_code=None, result=resultado), _sanitize)

    bruto = repr(linha)
    assert CPF not in bruto
    assert "52998224725" not in bruto
    assert "<cpf:" in linha["answer"]
    assert linha["result"]["citations"][0]["ref"] == cnpj_ref  # rastreabilidade preservada
