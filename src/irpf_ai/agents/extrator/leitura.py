"""Leitura comum: linhas com página e confiança, dinheiro, datas, CNPJ e o token do CPF."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from irpf_ai.agents.extrator.modelos import Campo, DocumentoEntrada

DINHEIRO = r"-?\d{1,3}(?:\.\d{3})*,\d{2}"
CNPJ = r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}"
DATA = r"\d{2}/\d{2}/\d{4}"
TOKEN_CPF = re.compile(r"<cpf:([0-9a-f]{64})>")
# CPF que a ingestão NÃO trocou (DV inválido) ainda aparece em dígitos: vai para revisão.
CPF_CRU = re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)")
_VALOR_FINAL = re.compile(rf"(?:R\$\s*)?({DINHEIRO})\s*$")


@dataclass(frozen=True)
class Linha:
    pagina: int
    texto: str  # como veio (pseudonimizado), sem espaços repetidos
    chave: str  # sem acento, maiúsculas: para reconhecer rótulos
    confianca: float


def chave(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in base if not unicodedata.combining(c)).upper()


def linhas(doc: DocumentoEntrada) -> list[Linha]:
    saida: list[Linha] = []
    for p in doc.paginas:
        confianca = 1.0 if p.confianca_ocr is None else float(p.confianca_ocr)
        for bruta in p.texto.splitlines():
            limpa = re.sub(r"\s+", " ", bruta).strip()
            if limpa:
                saida.append(Linha(p.numero, limpa, chave(limpa), confianca))
    return saida


def dinheiro(texto: str) -> Decimal:
    return Decimal(texto.replace(".", "").replace(",", "."))


def data_br(texto: str) -> date:
    d, m, a = (int(x) for x in texto.split("/"))
    return date(a, m, d)


def valor_da_linha(
    ls: list[Linha], i: int, parar: Callable[[Linha], bool], alcance: int = 3
) -> tuple[Decimal, Linha] | None:
    """Valor no fim da linha ``i``; com rótulo quebrado, o fim de uma das próximas linhas
    (até ``alcance``), parando antes de qualquer linha em que ``parar`` seja verdadeiro (o
    próximo item ou quadro). Não consome nada: o chamador vê qual linha foi usada."""
    for j in range(i, min(i + 1 + alcance, len(ls))):
        if j > i and parar(ls[j]):
            return None
        if m := _VALOR_FINAL.search(ls[j].texto):
            return dinheiro(m.group(1)), ls[j]
    return None


def campo(valor: object, linha: Linha) -> Campo:
    return Campo(valor, linha.pagina, linha.texto, linha.confianca)  # type: ignore[arg-type]


def digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto)
