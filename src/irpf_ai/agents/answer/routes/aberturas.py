"""Quem governa cada linha de um texto normativo (ADR 0002, seção 5a; #200).

"1.1 - despesas reembolsadas" não diz nada sem "1 - gastos com saúde, exceto:" e sem "Podem ser
deduzidos:". A citação leva o CONTEXTO da linha: quem a governa, quem governa essa outra, e assim
até o começo do texto.

A regra é positiva: quem governa uma linha é a de cima. Só se pula linha com prova de que ela não
manda na de baixo: a numeração mostra que é o item anterior da mesma lista, ou são frases completas,
que se sustentam sozinhas e não anunciam nada. O que a prova não alcança vai junto na citação, como
na fonte. Os cortes foram medidos no conteúdo público da Receita (896 dispositivos).
"""

import re
from collections.abc import Sequence
from itertools import pairwise
from typing import NamedTuple

type Pais = Sequence[int | None]  # para cada linha, o índice de quem a governa


class _Item(NamedTuple):
    lista: str  # prefixo, tipo e fecho: "1.2 -" e "1.3 -" são da mesma lista; "2.1 -" e "1)", não
    ordem: int | None  # None: o marcador não diz a ordem ("-")


_MARCADOR = re.compile(
    r"(?P<sinal>[-\u2013\u2014\u2022*#])\s*(?=\S)"
    r"|(?P<prefixo>\(?(?:\w{1,3}\.)*)(?:(?P<n>\d{1,3})|(?P<l>[a-z]{1,2})|(?P<r>[IVXLC]+))"
    r"\s*(?P<fecho>\)|[-\u2013\u2014]|\.(?=\s))"
)
_ROMANOS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
# Começo com cara de marcador que o padrão acima não conhece ("9º ", "NOTA: ", "A - ").
_SUSPEITO = re.compile(r"[^\w\s]{0,2}\w{1,5}(?:[.-]\w{1,3})*\s?[)\-\u2013\u2014:\u00ba\u00b0.]\s")
# A linha que não começa assim continua a de cima: a fonte parte a frase em "do art." / "102 da...".
_COMECO = re.compile(r"[(\u201c\"]?[A-ZÀ-Ý]")
CURTA = 40  # "Tal gasto não é dedutível." e "Exceto:" não dizem sozinhas do que tratam
_PONTUADA = re.compile(r"[.!:][)\u201d\"]?$")  # sem isso é título, curto por natureza
# Sem ponto no fim, "Não dedutíveis (lista)" é título. A base legal vem toda entre parênteses.
_COMPLETA = re.compile(
    r"[.!][)\u201d\"]?$|^\((?:Lei|Decreto|Instrução|Regulamento|Solução|Parecer|Ato|Constituição"
    r"|Convenção|Ação|Medida)\b.*\)$"
)
_SEGUE = re.compile(r";(?: e| ou| e/ou)?$")
_ANUNCIA = re.compile(r"\b(?:abaixo|a seguir|seguem|seguintes)\b", re.IGNORECASE)
_ATENCAO = re.compile(r"atenção(?: \d+)?\s*:$", re.IGNORECASE)


def governantes(linhas: Sequence[str]) -> tuple[int | None, ...]:
    itens = [_item(linha) for linha in linhas]
    pais: list[int | None] = []
    for i, item in enumerate(itens):
        if i == 0:
            pais.append(None)
        elif item is None:
            pais.append(_acima_da_frase(linhas, itens, i))
        else:
            irmao = _irmao(linhas, itens, pais, i, item)
            pais.append(i - 1 if irmao is None else pais[irmao])
    return tuple(pais)


def contexto(pais: Pais, i: int) -> list[int]:
    """Quem governa a linha `i`, de fora para dentro."""
    acima: list[int] = []
    pai = pais[i]
    while pai is not None:
        acima.insert(0, pai)
        pai = pais[pai]
    return acima


def anunciadas(linhas: Sequence[str], pais: Pais, i: int) -> range:
    """O que a linha `i` anuncia, se acaba em dois-pontos: a de baixo e a lista que ela governa."""
    fim = i + 1
    if linhas[i][-1] == ":":
        fim = min(i + 2, len(linhas))
        for k in range(fim, len(linhas)):
            item = _item(linhas[k])
            if i not in contexto(pais, k) or not (item or _solta(linhas[k])):
                break
            fim = k + 1 if item else fim  # a frase só vai se a lista continua depois dela
    return range(i + 1, fim)


def _acima_da_frase(linhas: Sequence[str], itens: Sequence[_Item | None], i: int) -> int | None:
    """Uma frase nova sobe pelas que se sustentam sozinhas até o título ou o começo do texto. Se acha
    uma lista ou uma abertura no caminho, não há prova de que acabou: a linha de cima vai junto."""
    linha = linhas[i]
    if _curta(linha) or not _COMECO.match(linha) or _SUSPEITO.match(linha):
        return i - 1
    for k in range(i - 1, -1, -1):
        if itens[k] is not None:
            return i - 1
        if not _solta(linhas[k]):
            titulo = not (linhas[k][-1] in ":;,.!" or _SUSPEITO.match(linhas[k]))
            return k if titulo else i - 1
    return None


def _irmao(
    linhas: Sequence[str], itens: Sequence[_Item | None], pais: Pais, i: int, item: _Item
) -> int | None:
    """O item anterior da mesma lista, se a numeração provar que é ele."""
    acima = linhas[i - 1]
    if _ANUNCIA.search(acima) or not (_COMPLETA.search(acima) or _SEGUE.search(acima)):
        return None  # sem pontuação que a feche, a linha de cima pode ter aberto um nível a mais
    anterior = item if item.ordem is None else item._replace(ordem=item.ordem - 1)
    abertos = [k for k in (i - 1, *contexto(pais, i - 1)) if itens[k] == anterior]
    # Dois níveis abertos com a mesma numeração, ou frase entre os dois itens: não há prova.
    return abertos[0] if len(abertos) == 1 and all(itens[abertos[0] : i]) else None


def _curta(linha: str) -> bool:
    pontuada = _PONTUADA.search(linha) and not _ATENCAO.match(linha)
    return len(linha) < CURTA and bool(pontuada)


def _solta(linha: str) -> bool:
    """Frase completa, que se sustenta sozinha e não anuncia a de baixo: não governa ninguém."""
    if _curta(linha) or _ANUNCIA.search(linha) or _SUSPEITO.match(linha):
        return False
    return bool(_COMPLETA.search(linha) or _ATENCAO.match(linha))


def _item(linha: str) -> _Item | None:
    if (m := _MARCADOR.match(linha)) is None:
        return None
    if m["sinal"]:
        return _Item(m["sinal"], None)
    # A fonte mistura os traços na mesma numeração ("2 -", "3 \u2013").
    prefixo, fecho = m["prefixo"], m["fecho"] if m["fecho"] in ")." else "-"
    if m["n"]:
        return _Item(f"{prefixo}1{fecho}", int(m["n"]))
    if m["l"]:
        ordem = 0
        for letra in m["l"]:
            ordem = ordem * 26 + ord(letra) - ord("a") + 1
        return _Item(f"{prefixo}a{fecho}", ordem)
    valores = [*(_ROMANOS[letra] for letra in m["r"]), 0]
    romano = sum(-v if v < proximo else v for v, proximo in pairwise(valores))
    return _Item(f"{prefixo}I{fecho}", romano)
