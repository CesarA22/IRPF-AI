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


def test_cpf_em_chave_aninhada_de_props_e_pseudonimizado() -> None:
    cnpj_ref = "PessoaJuridica:11222333000181"
    resultado = AnswerResult(
        answer="ok",
        claims=[ClaimOut(texto="ok", citacoes=[cnpj_ref], natureza="fato_grafo", origem="codigo")],
        citations=[
            Citation(
                ref=cnpj_ref,
                label="PessoaJuridica",
                props={"dependentes": [{f"titular {CPF}": "valor"}]},
            )
        ],
        confidence=1.0,
        agent_version="teste",
    )

    linha = audit_row(_outcome(status="done", error_code=None, result=resultado), _sanitize)

    assert CPF not in repr(linha)
    (chave,) = linha["result"]["citations"][0]["props"]["dependentes"][0]
    assert chave.startswith("titular <cpf:")


def test_caractere_nulo_sai_de_todo_texto_inclusive_chaves() -> None:
    resultado = AnswerResult(
        answer="a\x00b",
        claims=[
            ClaimOut(texto="c\x00d", citacoes=["Dossie:x"], natureza="fato_grafo", origem="llm")
        ],
        citations=[Citation(ref="Dossie:x", label="Dossie", props={"k\x00": "v\x00"})],
        confidence=1.0,
        agent_version="teste",
    )

    linha = audit_row(_outcome(status="done", error_code=None, result=resultado), _sanitize)

    assert "\x00" not in repr(linha)
    assert linha["answer"] == "ab"


def test_linha_leva_o_evento_id_interno() -> None:
    um, outro = _outcome(), _outcome()
    assert audit_row(um, _sanitize)["evento_id"] == um.evento_id
    assert um.evento_id != outro.evento_id  # mesmo request_id, eventos diferentes
