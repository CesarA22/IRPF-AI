import pytest
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.db.feedback import MAX_COMENTARIO, FeedbackRecord, comentario_seguro, gravar_feedback

CHAVE = SecretStr("chave-de-teste-com-pelo-menos-32-caracteres")
CPF = "529.982.247-25"


@pytest.mark.parametrize("comentario", [None, "", "   "])
def test_comentario_vazio_vira_nulo(comentario: str | None) -> None:
    assert comentario_seguro(comentario, CHAVE) is None


def test_comentario_e_pseudonimizado() -> None:
    seguro = comentario_seguro(f"errou o titular {CPF}", CHAVE)

    assert seguro == pseudonimizar_texto(f"errou o titular {CPF}", CHAVE)
    assert "52998224725" not in (seguro or "")


def test_comentario_longo_e_cortado_depois_de_pseudonimizar() -> None:
    longo = "x" * (MAX_COMENTARIO - 5) + f" {CPF}"

    seguro = comentario_seguro(longo, CHAVE) or ""

    assert len(seguro) == MAX_COMENTARIO
    assert "529" not in seguro  # o corte não deixa um CPF pela metade em claro


async def test_avaliacao_invalida_e_recusada_antes_do_banco() -> None:
    feedback = FeedbackRecord(
        request_id="r",
        conversation_id="c",
        avaliacao="talvez",  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError, match="correta"):
        await gravar_feedback(object(), feedback, chave=CHAVE)  # type: ignore[arg-type]


def test_caractere_nulo_sai_do_comentario() -> None:
    assert comentario_seguro("ok\x00 colado", CHAVE) == "ok colado"
    assert comentario_seguro("\x00", CHAVE) is None
