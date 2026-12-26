"""O texto do escritório não sai com a resposta: nem no link público, nem em arquivo (#200)."""

import json
from typing import Any

import pytest

from irpf_ai.agents.contract import AnswerResult, Citation, ClaimOut, Tabela
from irpf_ai.agents.interno import OMITIDO, interna, sem_texto_interno

RECEITA = "Dispositivo:rfb:perguntao-2026:q375"
INTERNO = "Dispositivo:cp:treinamento-dirpf-2026:s07"
SEGREDO = "Manual interno (Treinamento), “Título sigiloso”: “Procedimento sigiloso do escritório.”"
PUBLICO = "Manual da Receita Federal, pergunta 375, “Marca-passo”: “Sim, é dedutível.”"


def afirmacao(texto: str, *refs: str, **campos: Any) -> ClaimOut:
    return ClaimOut(
        texto=texto, citacoes=list(refs), natureza="fato_grafo", origem="codigo", **campos
    )


def resultado(resposta: str, *afirmacoes: ClaimOut, **campos: Any) -> dict[str, Any]:
    refs = dict.fromkeys(r for a in afirmacoes for r in a.citacoes)
    citacoes = [
        Citation(ref=r, label=r.split(":")[0], status="proposto", texto=f"Texto de {r}: sigiloso",
                 props={"referencia": "Título sigiloso"} if interna(r) else {"titulo": "Manual"})
        for r in (*refs, *campos.pop("citadas", ()))
    ]  # fmt: skip
    return AnswerResult(answer=resposta, claims=list(afirmacoes), citations=citacoes,
                        confidence=0.9, agent_version="x", **campos).model_dump(mode="json")  # fmt: skip


@pytest.mark.parametrize(
    ("ref", "esperado"),
    [
        (RECEITA, False),
        ("Dispositivo:urn:lex:br:federal:lei:1995-12-26;9250!art8", False),
        ("Trecho:rfb:perguntao-2026:q375#1", False),
        (INTERNO, True),
        ("Trecho:cp:treinamento-dirpf-2026:s07#1", True),
        ("Interpretacao:caso-012", True),
        ("Dispositivo:fonte-nova:1", True),  # origem desconhecida nasce interna
        ("Dispositivo:xrfb:1", True),
        ("Fonte:cp:manual-interno", False),  # o nome da fonte já é público no seed
        ("Dossie:SINT-CT-001", False),
        ("Consulta:1", False),
    ],
)
def test_so_o_texto_da_receita_e_da_lei_e_publico(ref: str, esperado: bool) -> None:
    assert interna(ref) is esperado


def test_o_texto_interno_sai_de_todos_os_campos_e_o_resto_fica() -> None:
    original = resultado(
        f"- {PUBLICO}\n- {SEGREDO} _(proposto)_",
        afirmacao(PUBLICO, RECEITA),
        afirmacao(SEGREDO, INTERNO, "Fonte:cp:manual-interno", sinalizacoes=["proposto"]),
    )

    limpo = sem_texto_interno(original)

    assert limpo["answer"] == f"- {PUBLICO}\n- {OMITIDO} _(proposto)_"
    assert [c["texto"] for c in limpo["claims"]] == [PUBLICO, OMITIDO]
    assert limpo["claims"][1]["citacoes"] == [INTERNO, "Fonte:cp:manual-interno"]
    receita, interno, fonte = limpo["citations"]
    assert (receita, fonte) == (original["citations"][0], original["citations"][2])
    assert interno == {**original["citations"][1], "texto": None, "props": {}}
    assert "Título sigiloso" not in json.dumps(limpo, ensure_ascii=False)
    AnswerResult.model_validate(limpo)  # continua no contrato: o offline dos evals o reproduz
    assert original["claims"][1]["texto"] == SEGREDO  # o original não muda


def test_texto_que_contem_outro_nao_deixa_sobra() -> None:
    curto, longo = "Declare no grupo sigiloso", "Declare no grupo sigiloso, código sigiloso 99."

    limpo = sem_texto_interno(
        resultado(f"- {curto}\n- {longo}", afirmacao(curto, INTERNO), afirmacao(longo, INTERNO))
    )

    assert limpo["answer"] == f"- {OMITIDO}\n- {OMITIDO}"


def _tabela(*refs_por_linha: list[str]) -> Tabela:
    linhas = [[f"célula {i} sigilosa", "2"] for i, _ in enumerate(refs_por_linha)]
    return Tabela(
        titulo="T", colunas=["A", "B"], linhas=linhas, citacoes_por_linha=list(refs_por_linha)
    )


@pytest.mark.parametrize(
    ("resposta", "campos"),
    [
        # A tabela vai em markdown no texto: a célula não dá para achar e trocar com segurança.
        (f"- {SEGREDO}\n\n| célula 1 sigilosa |", {"tables": [_tabela([RECEITA], [INTERNO])]}),
        # A resposta foi reescrita, e o texto da afirmação já não está nela.
        ("- Procedimento sigiloso, com outras palavras", {}),
        # A fonte interna está nas citações, e nenhuma afirmação diz qual parte é dela.
        (f"- {SEGREDO} e mais isto, sigiloso", {"citadas": ["Trecho:cp:outro"]}),
    ],
)
def test_sem_saber_qual_parte_e_interna_a_resposta_inteira_sai(
    resposta: str, campos: dict[str, Any]
) -> None:
    fatos = (afirmacao(PUBLICO, RECEITA), afirmacao(SEGREDO, INTERNO))

    limpo = sem_texto_interno(resultado(resposta, *fatos, **campos))

    assert limpo["answer"] == OMITIDO
    linhas = [linha for t in limpo["tables"] for linha in t["linhas"]]
    assert linhas in ([], [["célula 0 sigilosa", "2"], [OMITIDO, OMITIDO]])
    AnswerResult.model_validate(limpo)


def test_sem_fonte_interna_nada_muda() -> None:
    original = resultado(f"- {PUBLICO}", afirmacao(PUBLICO, RECEITA), tables=[_tabela([RECEITA])])

    assert sem_texto_interno(original) == original
    assert sem_texto_interno({"answer": "Oi"}) == {"answer": "Oi"}
