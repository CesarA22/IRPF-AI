"""O montador do texto da resposta: um só para o agente e para a guarda do texto interno."""

import json
import random
from pathlib import Path

import pytest
from markdown_it import MarkdownIt

from irpf_ai.agents.composicao import compor, prosa_e_itens, tabela_markdown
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


def _fato(texto: str, *sinais: str) -> ClaimOut:
    return ClaimOut(texto=texto, citacoes=[REF], natureza="orientacao_receita", origem="codigo",
                    sinalizacoes=list(sinais))  # fmt: skip


def test_a_citacao_de_varias_linhas_e_um_item_so_com_a_marca_antes() -> None:
    citacao = "Manual, “Prazo”:\n“Podem:\n- livro;\n1. curso.”"
    # Dois espaços no fim: quebra. Dois no começo: a linha segue no mesmo item da lista.
    markdown = "Manual, “Prazo”:  \n  “Podem:  \n  \\- livro;  \n  1\\. curso.”"
    assert compor([_fato(citacao), _fato("Fato.")]) == f"- {markdown}\n- Fato."
    proposta, nota = compor([_fato(citacao, "proposto")]).split("\n\n")
    assert proposta == f"- _(proposto)_ {markdown}"
    assert nota.startswith("_Itens marcados como proposto")


def test_a_linha_de_cada_item_conta_as_quebras_de_dentro_das_afirmacoes() -> None:
    """A linha em branco no meio de uma afirmação dá mais de um bloco, e a ordem dela já não serve."""
    prosa = _fato("Um resumo.\n\nEm dois parágrafos.").model_copy(update={"origem": "llm"})
    fatos = [
        _fato("Um."),
        _fato("Dois.\n\n\n- e meio", "proposto"),
        _fato("Três:\n“a\nb”"),
        _fato("Fim."),
    ]

    for claims in (fatos, [fatos[0], prosa, *fatos[1:]]):
        texto, onde = prosa_e_itens(claims)

        assert [c for _, c in onde] == fatos
        linhas = texto.split("\n")
        assert [linhas[n] for n, _ in onde] == [
            "- Um.",
            "- _(proposto)_ Dois.  ",
            "- Três:  ",
            "- Fim.",
        ]
        assert compor(claims).startswith(texto)


# Como a página do link público lê a resposta: CommonMark com tabela e riscado.
_MD = MarkdownIt("commonmark").enable(["table", "strikethrough"])
_COMECOS = ["- ", "+ ", "* ", "1. ", "1) ", "2025. ", "# ", "## ", "> ", "---", "===", ":--", "-:", ">", "| ",
            "    ", "\t", "~~~", "```", "[x]: ", "[ ] ", "- - ", "1.", "-", "#", ""]  # fmt: skip
_MEIOS = ["*a*", "__b__", "`c`", "[d](http://e)", "![f](g)", "<b>h</b>", "<http://i>", "&nbsp;",
          "&#45;", "~~j~~", "a | b", "\\", "\\*", "_(proposto)_", "R$ 5,00", "10%", "p. 3", " "]  # fmt: skip


@pytest.mark.parametrize("semente", range(40))
def test_nenhum_caractere_da_fonte_vira_sintaxe(semente: int) -> None:
    """O parser lê de volta só o texto: um item por afirmação, sem lista dentro, título, link nem
    ênfase, qualquer que seja o começo ou o meio de cada linha."""
    r = random.Random(semente)  # noqa: S311 (sorteio de teste, reproduzível)

    def linha() -> str:  # às vezes só o começo: "---", "1." e ":--" são a linha inteira
        meio = "".join(r.choices(_MEIOS, k=3)) + "x"
        return r.choice(_COMECOS) + r.choice(["", meio, meio]) or "x"

    textos = ["\n".join(linha() for _ in range(5)) + "\nfim" for _ in range(20)]
    tokens = _MD.parse(compor([_fato(t) for t in textos]))

    assert {t.type for t in tokens} == {
        "bullet_list_open", "list_item_open", "paragraph_open", "inline", "paragraph_close",
        "list_item_close", "bullet_list_close",
    }  # fmt: skip
    assert sum(t.type == "bullet_list_open" for t in tokens) == 1
    itens = [t.children or [] for t in tokens if t.type == "inline"]
    assert {n.type for filhos in itens for n in filhos} <= {"text", "text_special", "hardbreak"}
    lidos = ["".join("\n" if n.type == "hardbreak" else n.content for n in f) for f in itens]
    assert [_linhas(x) for x in lidos] == [_linhas(t) for t in textos]


def _linhas(texto: str) -> list[str]:
    """O recuo conta (o espaço que não some vale por um espaço); o fim da linha, não."""
    return [x.translate({0xA0: " ", 9: " "}).rstrip() for x in texto.split("\n")]


def test_toda_quebra_de_linha_conta_e_a_prosa_tambem_e_dado() -> None:
    assert compor([_fato("a\r\n- b\u2028- c")]) == "- a  \n  \\- b  \n  \\- c"
    prosa = _fato("O *total*.").model_copy(update={"origem": "llm"})
    assert compor([prosa, _fato("Fato.")]) == "**Resumo:** O \\*total\\*.\n\n- Fato."


def test_endereco_solto_nao_leva_o_escape_seguinte() -> None:
    """A página transforma endereço solto em link, e a barra depois dele entraria no endereço."""
    texto = "Veja https://a.br[b](http://c) e www.d.br*e*."
    assert compor([_fato(texto)]) == ("- Veja https\\://a.br\\[b](http\\://c) e www\\.d.br\\*e\\*.")


def test_celula_da_tabela_tambem_e_dado() -> None:
    tabela = Tabela(titulo="*T*", colunas=["A"], linhas=[["[x](http://y) _z_"]],
                    citacoes_por_linha=[[REF]])  # fmt: skip
    inline = [t for t in _MD.parse(tabela_markdown(tabela)) if t.type == "inline"]
    assert ["".join(n.content for n in t.children or []) for t in inline] == [
        "*T*", "A", "[x](http://y) _z_"
    ]  # fmt: skip
    assert not any(n.type == "link_open" for t in inline for n in t.children or [])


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
