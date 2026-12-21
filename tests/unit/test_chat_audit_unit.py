from irpf_ai.agents.contract import AnswerResult, ModelUsage, UsageSummary
from irpf_ai.api.chat_service import ChatOutcome
from irpf_ai.db.audit import audit_row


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
    linha = audit_row(_outcome())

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

    linha = audit_row(_outcome(status="done", error_code=None, result=resultado))

    assert linha["abstention_reason"] == "sem_contexto"
    assert linha["cost_usd"] == 0.25
    assert linha["prompt_versions"] == {"agente.gerador": "1"}
    assert AnswerResult.model_validate(linha["result"]) == resultado
