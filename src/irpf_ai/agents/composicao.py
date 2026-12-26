"""O texto da resposta, montado das afirmações e das tabelas (ADR 0002, seção 4).

Um montador só: o agente escreve a resposta por aqui, e a guarda do texto interno (`interno.py`)
confere por aqui se tudo o que está no texto tem dono.

A resposta é markdown, e o texto das afirmações é dado: nenhum caractere dele vira sintaxe. Uma
linha da fonte que começa com "- " continua linha da citação, e não outro item da resposta (#200).
"""

import re
from collections.abc import Callable, Sequence

from irpf_ai.agents.contract import ClaimOut, Tabela

# O que abre ênfase, código, link, HTML, entidade ou célula, em qualquer ponto da linha. No endereço
# solto ("http://", "www."), o leitor levaria para dentro dele a barra do escape seguinte.
_SINTAXE = re.compile(r"[\\`*_\[<|~&]|:(?=//)|(?<=[wW]{3})\.")
# O ponto da linha que leva o escape para ela não abrir lista, citação, título, régua nem tabela.
_COMECO = re.compile(r"^(?:(?=[-+=#>:])|\d{1,9}(?=[.)](?:\s|$)))")
_RECUO = re.compile(r"^\s+")


def _escapado(texto: str) -> str:
    return _SINTAXE.sub(r"\\\g<0>", texto)


def compor(claims: Sequence[ClaimOut], tabelas: Sequence[Tabela] = ()) -> str:
    partes = [prosa_e_itens(claims)[0], *map(tabela_markdown, tabelas)]
    if any("proposto" in c.sinalizacoes for c in claims):
        partes.append("_Itens marcados como proposto ainda não foram aprovados pelo escritório._")
    return "\n\n".join(partes)


def prosa_e_itens(claims: Sequence[ClaimOut]) -> tuple[str, list[tuple[int, ClaimOut]]]:
    """O começo da resposta (a prosa do modelo e um item por afirmação do código) e a linha dele em
    que começa o item de cada afirmação. A ordem das afirmações não basta para achar o item: a que
    tem linha em branco no meio dá mais de um bloco de markdown (#267)."""
    prosa = " ".join(literal(c.texto) for c in claims if c.origem == "llm")
    cabeca = f"**Resumo:** {prosa}\n\n" if prosa else ""
    linha = cabeca.count("\n")
    itens: list[str] = []
    onde: list[tuple[int, ClaimOut]] = []
    for claim in claims:
        if claim.origem == "codigo":
            itens.append(item(literal(claim.texto), proposto="proposto" in claim.sinalizacoes))
            onde.append((linha, claim))
            linha += itens[-1].count("\n") + 1
    return cabeca + "\n".join(itens), onde


def literal(texto: str, escapar: Callable[[str], str] = _escapado) -> str:
    """O markdown que se lê como o texto. A quebra de linha continua quebra, dentro do mesmo item, e
    o recuo vira espaço que não some."""
    linhas = (_RECUO.sub(lambda m: "\u00a0" * len(m[0]), x) for x in texto.splitlines())
    return "  \n  ".join(_COMECO.sub(r"\g<0>\\", escapar(x)) for x in linhas)


def item(texto: str, *, proposto: bool) -> str:
    """O item da lista. Com várias linhas, a marca de proposto vem antes do texto: no fim, só a
    última pareceria proposta."""
    if not proposto:
        return f"- {texto}"
    return f"- _(proposto)_ {texto}" if "\n" in texto else f"- {texto} _(proposto)_"


def tabela_markdown(tabela: Tabela) -> str:
    def celula(texto: str) -> str:
        return _escapado(" ".join(texto.splitlines()))

    cabecalho = "| " + " | ".join(map(celula, tabela.colunas)) + " |"
    regua = "|" + "|".join("---" for _ in tabela.colunas) + "|"
    corpo = ["| " + " | ".join(map(celula, linha)) + " |" for linha in tabela.linhas]
    return "\n".join([f"**{celula(tabela.titulo)}**", "", cabecalho, regua, *corpo])
