"""O texto do escritório não sai com a resposta: nem no link público, nem em arquivo (#200)."""

import json
from typing import Any

import pytest

from irpf_ai.agents.composicao import compor
from irpf_ai.agents.contract import (
    AnswerResult,
    Citation,
    ClaimOut,
    Natureza,
    Tabela,
    VerificationStep,
)
from irpf_ai.agents.interno import OMITIDO, interna, publica, sem_texto_interno

RECEITA = "Dispositivo:rfb:perguntao-2026:q375"
LEI = "Dispositivo:urn:lex:br:federal:lei:1995-12-26;9250!art8"
INTERNO = "Dispositivo:cp:treinamento-dirpf-2026:s07"
SEGREDO = "Manual interno (Treinamento), “Título sigiloso”: “Procedimento sigiloso do escritório.”"
PUBLICO = "Manual da Receita Federal, pergunta 375, “Marca-passo”: “Sim, é dedutível.”"


def afirmacao(texto: str, *refs: str, natureza: Natureza = "fato_grafo", **campos: Any) -> ClaimOut:
    campos = {"origem": "codigo", **campos}
    return ClaimOut(texto=texto, citacoes=list(refs), natureza=natureza, **campos)


def resultado(*afirmacoes: ClaimOut, resposta: str | None = None, **campos: Any) -> dict[str, Any]:
    """O resultado como o agente o grava; `resposta` troca o texto que ele montaria."""
    refs = dict.fromkeys(r for a in afirmacoes for r in a.citacoes)
    refs |= dict.fromkeys(
        r for t in campos.get("tables", ()) for linha in t.citacoes_por_linha for r in linha
    )
    citacoes = [
        Citation(ref=r, label=r.split(":")[0], status="proposto", texto=f"Texto de {r}: sigiloso",
                 props={"referencia": "Título sigiloso"} if interna(r) else {"titulo": "Manual"})
        for r in (*refs, *campos.pop("citadas", ()))
    ]  # fmt: skip
    texto = compor(afirmacoes, campos.get("tables", ())) if resposta is None else resposta
    return AnswerResult(answer=texto, claims=list(afirmacoes), citations=citacoes,
                        confidence=0.9, agent_version="x", **campos).model_dump(mode="json")  # fmt: skip


def tabela(*refs_por_linha: str, marca: str = "comum") -> Tabela:
    linhas = [[f"célula {i} {marca}", "2"] for i, _ in enumerate(refs_por_linha)]
    return Tabela(titulo=f"Título {marca}", colunas=[f"Coluna {marca}", "B"], linhas=linhas,
                  citacoes_por_linha=[[r] for r in refs_por_linha])  # fmt: skip


@pytest.mark.parametrize(
    ("ref", "esperado"),
    [
        (RECEITA, False),
        (LEI, False),
        ("Trecho:rfb:perguntao-2026:q375#1", False),
        (INTERNO, True),
        ("Trecho:cp:treinamento-dirpf-2026:s07#1", True),
        # A interpretação é sempre do escritório, seja qual for a chave dela.
        ("Interpretacao:caso-012", True),
        ("Interpretacao:rfb:perguntao-2026:q375:nota", True),
        ("Interpretacao:urn:lex:br:federal:lei:1995;9250!art25:nota", True),
        ("Dispositivo:fonte-nova:1", True),  # origem desconhecida nasce interna
        ("Dispositivo:xrfb:1", True),
        ("Fonte:cp:manual-interno", False),  # o nome da fonte já é público no seed
        ("Dossie:SINT-CT-001", False),
        ("Consulta:1", False),
    ],
)
def test_so_o_texto_da_receita_e_da_lei_e_publico(ref: str, esperado: bool) -> None:
    assert interna(ref) is esperado


@pytest.mark.parametrize(
    ("ref", "esperado"),
    [
        ("Dispositivo:rfb:manual/q1", True),
        ("Dispositivo:urn:lex:br:federal:lei:1995-12-26;9250", True),
        ("Trecho:rfb:manual/q1#t1", True),
        ("Fonte:rfb:manual-receita-federal", True),
        ("Dispositivo:cp:manual:s01", False),
        ("Fonte:cp:manual-interno", False),
        ("Dispositivo:cp:rfb:q1", False),
        # A chave pode ter o prefixo da norma, e o texto não é dela.
        ("Interpretacao:rfb:manual/q1", False),
        ("Documento:rfb:informe", False),
        ("Consulta:1", False),
    ],
)
def test_publico_e_so_o_texto_da_receita_ou_da_lei(ref: str, esperado: bool) -> None:
    assert publica(ref) is esperado


def test_o_texto_interno_sai_de_todos_os_campos_e_o_resto_fica() -> None:
    original = resultado(
        afirmacao(PUBLICO, RECEITA),
        afirmacao(SEGREDO, INTERNO, "Fonte:cp:manual-interno", sinalizacoes=["proposto"]),
        verification=[VerificationStep(camada=2, regra="juiz", ok=True, detalhe="cita o sigiloso")],
    )

    limpo = sem_texto_interno(original)

    assert limpo["answer"].startswith(f"- {PUBLICO}\n- {OMITIDO} _(proposto)_\n\n_Itens marcados")
    assert [c["texto"] for c in limpo["claims"]] == [PUBLICO, OMITIDO]
    assert limpo["claims"][1]["citacoes"] == [INTERNO, "Fonte:cp:manual-interno"]
    receita, interno, fonte = limpo["citations"]
    assert (receita, fonte) == (original["citations"][0], original["citations"][2])
    assert interno == {**original["citations"][1], "texto": None, "props": {}}
    assert limpo["verification"] == [{**original["verification"][0], "detalhe": None}]
    assert "Título sigiloso" not in json.dumps(limpo, ensure_ascii=False)
    AnswerResult.model_validate(limpo)  # continua no contrato: o offline dos evals o reproduz
    assert original["claims"][1]["texto"] == SEGREDO  # o original não muda


@pytest.mark.parametrize("norma", [RECEITA, LEI])
def test_a_natureza_da_afirmacao_vale_mesmo_citando_so_norma_publica(norma: str) -> None:
    interpretacao = afirmacao("Leitura sigilosa.", norma, natureza="interpretacao_escritorio")

    limpo = sem_texto_interno(resultado(afirmacao(PUBLICO, norma, natureza="norma"), interpretacao))

    assert limpo["answer"] == f"- {PUBLICO}\n- {OMITIDO}"
    assert [c["texto"] for c in limpo["claims"]] == [PUBLICO, OMITIDO]
    assert limpo["citations"][0]["texto"] == f"Texto de {norma}: sigiloso"  # a norma é pública


def test_a_prosa_do_modelo_sai_porque_ele_leu_o_texto_interno() -> None:
    """A frase que cita só a Receita pode trazer o que o modelo leu no manual interno."""
    limpo = sem_texto_interno(
        resultado(
            afirmacao("Também vale o procedimento sigiloso.", RECEITA, origem="llm"),
            afirmacao(PUBLICO, RECEITA),
            afirmacao(SEGREDO, INTERNO),
        )
    )

    assert limpo["answer"] == f"- {PUBLICO}\n- {OMITIDO}"
    assert [c["texto"] for c in limpo["claims"]] == [PUBLICO, OMITIDO]


def test_resposta_so_com_prosa_do_modelo_sai_inteira() -> None:
    limpo = sem_texto_interno(resultado(afirmacao("Passo sigiloso.", INTERNO, origem="llm")))

    assert limpo["answer"] == OMITIDO
    assert [c["texto"] for c in limpo["claims"]] == [OMITIDO]


def test_tabela_com_linha_interna_sai_inteira_e_a_publica_fica() -> None:
    """O título e as colunas também podem vir da fonte interna: não basta cobrir a linha."""
    fato, publica = afirmacao(PUBLICO, RECEITA), tabela(RECEITA)
    mista = tabela(RECEITA, INTERNO, marca="sigilosa")

    limpo = sem_texto_interno(resultado(fato, tables=[mista, publica]))

    assert "célula" in limpo["answer"]
    assert "sigilosa" not in json.dumps(limpo, ensure_ascii=False)
    assert limpo["tables"] == [publica.model_dump(mode="json")]
    assert limpo["answer"] == f"{compor([fato], [publica])}\n\n{OMITIDO}"
    AnswerResult.model_validate(limpo)


INTERNA = afirmacao("Exige conferência manual.", INTERNO)


@pytest.mark.parametrize(
    ("resposta", "afirmacoes", "campos"),
    [
        # Resumo que nenhuma afirmação traz.
        ("**Resumo:** Aplique o procedimento sigiloso.\n\n- Exige conferência manual.", [INTERNA], {}),
        # A afirmação é só o começo da linha.
        ("- Exige conferência manual. Depois, o passo sigiloso.", [INTERNA], {}),
        # Sobra depois da última linha.
        ("- Exige conferência manual.\n\nPasso sigiloso.", [INTERNA], {}),
        # A resposta foi reescrita.
        ("- Conferência sigilosa, com outras palavras", [INTERNA], {}),
        # Célula de tabela que não está em `tables`.
        ("- Exige conferência manual.\n\n| célula sigilosa |", [INTERNA], {}),
        # A fonte interna está nas citações, e nada diz qual parte é dela.
        (None, [afirmacao("Passo sigiloso.", RECEITA)], {"citadas": ["Trecho:cp:outro"]}),
    ],
)  # fmt: skip
def test_texto_sem_atribuicao_tira_a_resposta_inteira(
    resposta: str | None, afirmacoes: list[ClaimOut], campos: dict[str, Any]
) -> None:
    fatos = [afirmacao(PUBLICO, RECEITA), *afirmacoes]
    if resposta is not None:
        resposta = resposta.replace("- Exige", f"- {PUBLICO}\n- Exige", 1)

    limpo = sem_texto_interno(resultado(*fatos, resposta=resposta, tables=[tabela(LEI)], **campos))

    assert limpo["answer"] == OMITIDO
    assert {c["texto"] for c in limpo["claims"]} == {OMITIDO}
    assert limpo["tables"] == []
    AnswerResult.model_validate(limpo)


@pytest.mark.parametrize("campo", ["claims", "tables"])
def test_resultado_antigo_fora_do_contrato_sai_omitido_sem_erro(campo: str) -> None:
    original = resultado(afirmacao(SEGREDO, INTERNO), tables=[tabela(RECEITA)])
    original[campo][0]["campo_antigo"] = 1

    limpo = sem_texto_interno(original)

    assert limpo["answer"] == OMITIDO
    assert "Título sigiloso" not in json.dumps(limpo, ensure_ascii=False)


def test_sem_fonte_interna_nada_muda() -> None:
    original = resultado(
        afirmacao("Em resumo.", RECEITA, origem="llm"),
        afirmacao(PUBLICO, RECEITA),
        tables=[tabela(RECEITA)],
        resposta="Texto qualquer, que nem confere com as afirmações.",
    )

    assert sem_texto_interno(original) == original
    assert sem_texto_interno({"answer": "Oi"}) == {"answer": "Oi"}
