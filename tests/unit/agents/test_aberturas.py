"""Quem governa cada linha (#200): só se pula o que a numeração ou a pontuação provam."""

import pytest

from irpf_ai.agents.answer.routes.aberturas import CURTA, anunciadas, contexto, governantes

PODEM, SAUDE = "Podem ser deduzidos:", "1 - saúde, exceto:"
REGRA = "A regra geral vale para todos os contribuintes."
LIMITE = "O limite anual é de R$ 3.561,50 por dependente."
RECIBO = "Os recibos devem ser guardados por cinco anos."
LEI = "(Lei nº 9.250, de 1995, art. 8º, § 2º)"


def contexto_de(alvo: str, *linhas: str) -> list[str]:
    return [linhas[k] for k in contexto(governantes(linhas), linhas.index(alvo))]


@pytest.mark.parametrize("sub", [("1.1 - ", "1.2 - "), ("a) ", "b) "), ("I - ", "II - ")])
def test_a_sublista_leva_o_exceto_e_o_item_seguinte_nao(sub: tuple[str, str]) -> None:
    linhas = [PODEM, SAUDE, f"{sub[0]}reembolsos;", f"{sub[1]}estética;", "2 - instrução."]
    assert contexto_de(linhas[2], *linhas) == [PODEM, SAUDE]
    assert contexto_de(linhas[3], *linhas) == [PODEM, SAUDE]
    assert contexto_de(linhas[4], *linhas) == [PODEM]


def test_a_abertura_de_uma_alinea_de_1_nao_vai_para_o_2() -> None:
    linhas = [PODEM, "1 - saúde:", "a) menos:", "- reembolsos;", "2 - instrução."]
    assert contexto_de("- reembolsos;", *linhas) == linhas[:3]
    assert contexto_de("2 - instrução.", *linhas) == [PODEM]


@pytest.mark.parametrize(
    ("alvo", "linhas", "pulados"),
    [
        # Provado pela numeração: o item anterior da mesma lista, com o que ele aninha.
        ("2 - b.", [PODEM, "1 - a;", "2 - b."], ["1 - a;"]),
        ("2 - b.", [PODEM, "1 - a.", "2 - b."], ["1 - a."]),
        ("2 \u2013 b.", [PODEM, "1 - a;", "2 \u2013 b."], ["1 - a;"]),  # a fonte mistura os traços
        ("(b) b.", [PODEM, "(a) a;", "(b) b."], ["(a) a;"]),
        ("2. b.", [PODEM, "1. a;", "2. b."], ["1. a;"]),
        ("X - b.", [PODEM, "IX - a;", "X - b."], ["IX - a;"]),
        ("XL) b.", [PODEM, "XXXIX) a;", "XL) b."], ["XXXIX) a;"]),
        ("aa) b.", [PODEM, "z) a;", "aa) b."], ["z) a;"]),
        ("- b.", [PODEM, "- a; e", "- b."], ["- a; e"]),
        *((f"{x} b.", [PODEM, f"{x} a;", f"{x} b."], [f"{x} a;"]) for x in "-\u2013\u2014\u2022*#"),
        ("- b.", [PODEM, "- a:", "1) x;", "2) y.", "- b."], ["- a:", "1) x;", "2) y."]),
        # Sem prova, vai tudo. Dois níveis com a mesma numeração ou com o mesmo marcador:
        ("2 - b.", [PODEM, SAUDE, "1 - x;", "2 - b."], []),
        ("- y;", [PODEM, "- a, exceto:", "- x;", "- y;"], []),
        ("- b.", [PODEM, "- a, exceto:", "- x;", "- b."], []),
        # outra numeração, outro fecho, número pulado, primeiro item;
        ("b) b.", [PODEM, "1) a;", "b) b."], []),
        ("II - b.", [PODEM, "1 - a;", "II - b."], []),
        ("1.2 - b.", [PODEM, "2.1 - a;", "1.2 - b."], []),
        ("2) b.", [PODEM, "1 - a;", "2) b."], []),
        ("2. b.", [PODEM, "1 - a;", "2. b."], []),
        ("(b) b.", [PODEM, "a) a;", "(b) b."], []),
        ("\u2013 b.", [PODEM, "- a;", "\u2013 b."], []),
        ("3 - c.", [PODEM, "1 - a;", "3 - c."], []),
        ("1 - a.", [PODEM, REGRA, "1 - a."], []),
        # a linha de cima sem pontuação que a feche, ou que anuncia, pode ter aberto outro nível;
        ("2 - b.", [PODEM, "1 - a", "2 - b."], []),
        ("- b.", [PODEM, "- a, salvo,", "- b."], []),
        ("- b.", [PODEM, "- a, na forma abaixo.", "- b."], []),
        # frase no meio da numeração: ela pode ter virado a regra.
        ("2 - b.", [PODEM, "1 - a.", RECIBO, "2 - b."], []),
        ("2 - b.", [PODEM, "1 - a.", "Os que vêm agora não podem ser deduzidos.", "2 - b."], []),
        ("2 - b.", [PODEM, "1 - a.", "Não podem:", "2 - b."], []),
        ("2 - b.", [PODEM, "1 - a.", "Despesas não dedutíveis", "2 - b."], []),
        ("- b.", [PODEM, "- a:", "1) x.", RECIBO, "- b."], []),
    ],
)  # fmt: skip
def test_do_item_so_sai_o_que_a_numeracao_prova(
    alvo: str, linhas: list[str], pulados: list[str]
) -> None:
    acima = linhas[: linhas.index(alvo)]
    assert contexto_de(alvo, *linhas) == [x for x in acima if x not in pulados]


@pytest.mark.parametrize(
    ("alvo", "linhas", "governam"),
    [
        (LIMITE, [REGRA, LIMITE], []),
        (LIMITE, [LEI, LIMITE], []),
        (LEI, [REGRA, LEI], []),
        (f"“Dependente” é o que está na lista: {REGRA}",
         [REGRA, f"“Dependente” é o que está na lista: {REGRA}"], []),
        (LIMITE, [f"{RECIBO[:-1]} (ver a lei.)", f"A lei diz: “{REGRA}”", LIMITE], []),
        # Depois de uma lista, a frase pode ser do último item ("O limite é...") ou de ninguém.
        (LIMITE, [PODEM, "- a;", "- b.", LIMITE], [PODEM, "- b."]),
        (LIMITE, [PODEM, "- a;", "- b;", LIMITE], [PODEM, "- b;"]),
        (LIMITE, [PODEM, "1 - a:", "a) x;", "b) y.", LIMITE], [PODEM, "1 - a:", "b) y."]),
        (LIMITE, [PODEM, "- a.", RECIBO, LIMITE], [PODEM, "- a.", RECIBO]),
        (LIMITE, [REGRA, f"- {RECIBO}", LIMITE], [REGRA, f"- {RECIBO}"]),
        # Título (sem ponto no fim) governa até o próximo; pergunta também é título.
        (LIMITE, ["Não dedutíveis", RECIBO, LIMITE], ["Não dedutíveis"]),
        (LIMITE, ["Não dedutíveis (lista)", RECIBO, LIMITE], ["Não dedutíveis (lista)"]),
        (LIMITE, ["O que não entra?", RECIBO, LIMITE], ["O que não entra?"]),
        (LIMITE, ["Não dedutíveis", RECIBO, "Limite", LIMITE], ["Não dedutíveis", "Limite"]),
        (PODEM, ["Educação", REGRA, "Dedução", PODEM], ["Educação", "Dedução"]),
        # A abertura seguida de frases, e a frase que anuncia, governam o que vem depois.
        (LIMITE, ["Não se deduzem:", RECIBO, LIMITE], ["Não se deduzem:", RECIBO]),
        *((LIMITE, [frase, RECIBO, LIMITE], [frase, RECIBO]) for frase in (
            "Não podem ser deduzidos os gastos que estão abaixo.",
            "A seguir, os gastos que não podem ser deduzidos.",
            "Seguem os gastos que não podem ser deduzidos.",
            "Não podem ser deduzidos os seguintes gastos.")),
        # Frase curta não se sustenta nem prova que a de cima acabou: pode ser um título.
        ("Uniforme.", ["Despesas não dedutíveis.", "Uniforme."], ["Despesas não dedutíveis."]),
        (LIMITE, ["Despesas não dedutíveis.", RECIBO, LIMITE],
         ["Despesas não dedutíveis.", RECIBO]),
        ("Exceto:", [REGRA, "Exceto:", "- a."], [REGRA]),
        ("- a.", [REGRA, "Exceto:", "- a."], [REGRA, "Exceto:"]),
        # Só a base legal vem entre parênteses sem ponto: o resto pode ser subtítulo.
        (LIMITE, ["Despesas", "(que não podem ser deduzidas da renda)", LIMITE],
         ["Despesas", "(que não podem ser deduzidas da renda)"]),
        (LIMITE, ["Despesas", "(não dedutíveis.)", LIMITE], ["Despesas", "(não dedutíveis.)"]),
        (LIMITE, ["(Lei nº 9.250, de 1995) Não podem ser deduzidos:", RECIBO, LIMITE],
         ["(Lei nº 9.250, de 1995) Não podem ser deduzidos:", RECIBO]),
        # "Atenção:" é só destaque: não governa, mas também não esconde quem governa.
        (LIMITE, [REGRA, "Atenção:", RECIBO, LIMITE], []),
        (LIMITE, [REGRA, "Atenção 2:", RECIBO, LIMITE], []),
        ("- a;", [REGRA, "Atenção:", "- a;"], ["Atenção:"]),
        ("- a;", [PODEM, "Atenção:", "- a;"], [PODEM, "Atenção:"]),
        # Linha partida e marcador desconhecido: a de cima vai junto.
        ("menor valor.", [REGRA, "Vale o", "menor valor."], ["Vale o"]),
        ("menor que o do ano anterior, em qualquer caso.",
         [REGRA, "menor que o do ano anterior, em qualquer caso."], [REGRA]),
        ("102 da Constituição, para todos os contribuintes.",
         ["Não se aplica a esse caso a imunidade do art.",
          "102 da Constituição, para todos os contribuintes."],
         ["Não se aplica a esse caso a imunidade do art."]),
        ("A - gastos com saúde de todos os dependentes.",
         [REGRA, "A - gastos com saúde de todos os dependentes."], [REGRA]),
        (LIMITE, ["A - gastos que ninguém pode deduzir da renda.", LIMITE],
         ["A - gastos que ninguém pode deduzir da renda."]),
        (LIMITE, ["A - gastos", RECIBO, LIMITE], ["A - gastos", RECIBO]),
    ],
)  # fmt: skip
def test_da_frase_so_sai_o_que_ja_acabou(alvo: str, linhas: list[str], governam: list[str]) -> None:
    assert contexto_de(alvo, *linhas) == governam


@pytest.mark.parametrize(("tamanho", "governada"), [(CURTA - 1, [REGRA]), (CURTA, [])])
def test_o_corte_da_frase_curta(tamanho: int, governada: list[str]) -> None:
    for fim in (".", "!", ":", ".)", ".\u201d"):
        frase = f"F{'x' * (tamanho - 1 - len(fim))}{fim}"
        assert contexto_de(frase, REGRA, frase) == governada


def test_a_primeira_linha_nao_tem_quem_a_governe() -> None:
    assert governantes([]) == ()
    assert governantes(["- solta;", "Outra"]) == (None, 0)


@pytest.mark.parametrize(
    ("alvo", "linhas", "leva"),
    [
        (PODEM, [PODEM, "- a;", "- b."], ["- a;", "- b."]),
        (PODEM, [PODEM, "1 - a:", "- x;", "2 - b.", RECIBO], ["1 - a:", "- x;", "2 - b."]),
        ("1 - a:", [PODEM, "1 - a:", "- x;", "2 - b."], ["- x;"]),
        # A frase no meio da lista vai; a de depois da lista, e a que abre outra, não.
        (PODEM, [PODEM, "1 - a.", RECIBO, "2 - b.", LIMITE], ["1 - a.", RECIBO, "2 - b."]),
        (PODEM, [PODEM, "- a;", "Não podem:", "- b."], ["- a;"]),
        (PODEM, [PODEM, LIMITE, RECIBO], [LIMITE]),
        (PODEM, [REGRA, PODEM], []),
        (REGRA, [REGRA, "- a;"], []),
    ],
)  # fmt: skip
def test_quem_anuncia_leva_a_linha_de_baixo_e_a_lista(
    alvo: str, linhas: list[str], leva: list[str]
) -> None:
    levadas = anunciadas(linhas, governantes(linhas), linhas.index(alvo))
    assert [linhas[k] for k in levadas] == leva
