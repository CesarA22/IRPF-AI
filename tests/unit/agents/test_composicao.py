"""O montador do texto da resposta: um só para o agente e para a guarda do texto interno."""

import json
from pathlib import Path

from irpf_ai.agents.composicao import compor, tabela_markdown
from irpf_ai.agents.contract import AnswerResult, ClaimOut, Tabela

REF = "Consulta:1"


def test_prosa_depois_fatos_depois_tabelas_e_a_nota_do_proposto() -> None:
    prosa, segunda, fato, proposto = (
        ClaimOut(texto=t, citacoes=[REF], natureza="fato_grafo", origem=o, sinalizacoes=s)
        for t, o, s in (
            ("Em resumo.", "llm", []),
            ("E mais.", "llm", []),
            ("Fato.", "codigo", []),
            ("Outro.", "codigo", ["proposto"]),
        )
    )
    tabela = Tabela(titulo="T", colunas=["A"], linhas=[["1"]], citacoes_por_linha=[[REF]])
    nota = "_Itens marcados como proposto ainda não foram aprovados pelo escritório._"

    assert compor([fato]) == "- Fato."
    assert compor([prosa, segunda, fato]) == "**Resumo:** Em resumo. E mais.\n\n- Fato."
    assert compor([fato, proposto], [tabela]) == (
        f"- Fato.\n- Outro. _(proposto)_\n\n{tabela_markdown(tabela)}\n\n{nota}"
    )


def test_tabela_em_markdown_escapa_barras() -> None:
    tabela = Tabela(titulo="T|1", colunas=["A|2", "B"], linhas=[["x|y\nw", "z"]],
                    citacoes_por_linha=[[REF]])  # fmt: skip
    assert tabela_markdown(tabela) == ("**T\\|1**\n\n| A\\|2 | B |\n|---|---|\n| x\\|y w | z |")


def test_a_composicao_confere_com_as_respostas_gravadas() -> None:
    """Se o montador divergir do que o agente grava, toda resposta com fonte interna sairia
    omitida: as respostas reais versionadas provam que ele é o mesmo."""
    arquivo = Path(__file__).parents[3] / "evals/respostas/demo.json"
    gravadas = [
        AnswerResult.model_validate(r)
        for r in json.loads(arquivo.read_text(encoding="utf-8"))["respostas"].values()
    ]
    respondidas = [r for r in gravadas if not r.abstained]

    assert len(respondidas) > 20
    assert any(r.tables for r in respondidas)
    assert all(compor(r.claims, r.tables) == r.answer for r in respondidas)
