"""Leitura comum: linhas com página e confiança, dinheiro, datas, CNPJ e o token do CPF."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from irpf_ai.agents.extrator.modelos import Campo, DocumentoEntrada

# Valor monetário inteiro, padrão brasileiro: milhar com ponto ("18.000,50"), com espaço
# ("18 000,50"; espaço fino e NBSP já chegam como espaço) ou sem separador ("18000,50").
NUMERO = r"(?:\d{1,3}(?:\.\d{3})+|\d{1,3}(?: \d{3})+|\d+),\d{2}"
DINHEIRO = rf"-?{NUMERO}"
CNPJ = r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}"
DATA = r"\d{2}/\d{2}/\d{4}"
TOKEN_CPF = re.compile(r"<cpf:([0-9a-f]{64})>")
# Fronteira à esquerda: o valor nunca começa no meio de outro número ("18000,50" não vira
# "0,50") nem encostado numa letra ("7S0,00" não vira "0,00"). O sinal pode vir antes do "R$"
# ("-R$ 18.000,50") ou colado no número.
_VALOR_FINAL = re.compile(rf"(?<![\dA-Za-z.,])(-)?\s*(?:R\$\s*)?({DINHEIRO})\s*$")
# Vírgula decimal: o que vem depois dela num valor (dois caracteres, dígitos ou não).
_DECIMAIS = re.compile(r",([0-9A-Za-z]{1,2})(?![0-9A-Za-z])")
_PEDACO_FINAL = re.compile(r"[0-9A-Za-z]+$")
# Letras que o OCR troca por dígito. Sozinha, numa posição de grupo, uma delas conta como
# grupo ("Z 932,93" é "2 932,93" ilegível). Duas ou mais letras sem dígito ("DI", "BB") são
# palavra do rótulo e encerram o trecho; um só dígito trocado nunca produz isso.
PARECIDAS_COM_DIGITO = frozenset("OoQDIlZzSsGgBbTA")
# O agrupamento por espaço pega sempre o maior número bem formado mais à esquerda. Ele só é
# inequívoco se começa solto (início, espaço, "R$" ou o ":" que fecha o rótulo): "fonte 18 000,50"
# e "fonte:18 000,50" são 18.000,50, e "1.025/69 1 234,56" é 1.234,56; em "1.025/69 100 000,00"
# ele começa grudado em "/" e o "69" pode ser do rótulo: ambíguo.
_ANTES_DE_AGRUPADO = re.compile(r"(?:^|\s|R\$|:)$")
# Cara de dinheiro ("7S0,0", "18,7"): a linha quis trazer um valor, legível ou não.
PARECE_VALOR = re.compile(r"\d\s*,\s*\d")


@dataclass(frozen=True)
class Linha:
    pagina: int
    texto: str  # como veio (pseudonimizado), sem espaços repetidos
    chave: str  # sem acento, maiúsculas: para reconhecer rótulos
    confianca: float


def chave(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto).replace("\u2010", "-")  # o hífen do Word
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


def dinheiro(texto: str, negativo: bool = False) -> Decimal:
    valor = Decimal(re.sub(r"[.\s]", "", texto).replace(",", "."))
    return -abs(valor) if negativo else valor


def data_br(texto: str) -> date | None:
    """``dd/mm/aaaa`` → data; ``None`` se não existir (31/02): o chamador manda à revisão."""
    try:
        d, m, a = (int(x) for x in texto.split("/"))
        return date(a, m, d)
    except ValueError:
        return None


def ambiguo(texto: str, inicio: int, numero: str) -> bool:
    """O valor (que começa em ``inicio``) usa espaço como milhar sem um contexto que separe
    o rótulo do número? Então pode ter engolido um número do rótulo: sem valor, revisão."""
    if " " not in numero:
        return False
    antes = re.sub(r"-\s*$", "", texto[:inicio])
    return _ANTES_DE_AGRUPADO.search(antes) is None


class ValorAmbiguoError(ValueError):
    """Milhar com espaço sem contexto que separe o número do rótulo."""


class ValorIlegivelError(ValueError):
    """Token com cara de dinheiro e letra misturada aos dígitos (OCR corrompido)."""


def _grupo(pedaco: str) -> bool:
    return any(c.isdigit() for c in pedaco) or (len(pedaco) == 1 and pedaco in PARECIDAS_COM_DIGITO)


def grupos_antes_da_virgula(texto: str, virgula: int) -> list[str]:
    """O MAIOR trecho contíguo de grupos antes da vírgula decimal, da esquerda para a direita.

    Grupo: pedaço alfanumérico inteiro (não um pedaço de palavra) com dígito, ou uma letra só
    parecida com dígito. Entre dois grupos, um separador de milhar: ponto ou espaço (o espaço
    fino e o NBSP já chegam como espaço)."""
    grupos: list[str] = []
    fim = virgula
    while (m := _PEDACO_FINAL.search(texto, 0, fim)) is not None:
        inicio = m.start()
        if (inicio > 0 and texto[inicio - 1].isalnum()) or not _grupo(m.group(0)):
            break  # pedaço de palavra ("aplicação" → "o") ou palavra do rótulo
        grupos.append(m.group(0))
        if inicio == 0 or texto[inicio - 1] not in " .":
            break
        fim = inicio - 1
    return grupos[::-1]


def corrompido(texto: str) -> bool:
    """Algum valor da linha tem letra em qualquer grupo do trecho antes da vírgula decimal ou
    nos decimais ("7S0,00", "1.2O5,25", "2O 932,93", "1 2O0 000,00", "750,0O")? Então o valor
    INTEIRO é ilegível: o chamador manda à revisão, sem campo, e nunca devolve só os grupos
    finais."""
    for m in _DECIMAIS.finditer(texto):
        trecho = "".join(grupos_antes_da_virgula(texto, m.start())) + m.group(1)
        tem_grupo = trecho != m.group(1)
        if tem_grupo and any(c.isdigit() for c in trecho) and any(c.isalpha() for c in trecho):
            return True
    return False


def valores_no_fim(texto: str, n: int) -> tuple[str, list[Decimal]] | None:
    """Os ``n`` valores do fim da linha (da esquerda para a direita) e o rótulo antes deles,
    sem o ``:`` final. ``None`` se não houver ``n`` valores; ``ValorAmbiguoError`` se algum
    for ambíguo; ``ValorIlegivelError`` se a linha tiver valor corrompido (``corrompido``).
    Cada valor começa fora de outro número e de letra (``_VALOR_FINAL``)."""
    if corrompido(texto):
        raise ValorIlegivelError
    resto, valores = texto, []
    for _ in range(n):
        m = _VALOR_FINAL.search(resto)
        if m is None:
            return None
        if ambiguo(resto, m.start(2), m.group(2)):
            raise ValorAmbiguoError
        valores.append(dinheiro(m.group(2), negativo=m.group(1) is not None))
        resto = resto[: m.start()].rstrip()
    return resto.rstrip(":").strip(), valores[::-1]


def valor_da_linha(
    ls: list[Linha],
    i: int,
    parar: Callable[[Linha], bool],
    alcance: int = 3,
    rotulos: re.Pattern[str] | None = None,
) -> tuple[Decimal, Linha] | None:
    """Valor no fim da linha ``i``; com rótulo quebrado, o fim de uma das próximas linhas
    (até ``alcance``), parando antes de qualquer linha em que ``parar`` seja verdadeiro (o
    próximo item ou quadro). ``rotulos``: trechos numéricos conhecidos do layout (ex.:
    "DL - 1.025/69"), tirados antes da busca para não se juntarem ao valor. Não consome nada:
    o chamador vê qual linha foi usada (e o trecho da proveniência é a linha original). Linha
    com valor corrompido (``corrompido``) encerra a busca sem valor: revisão, nunca o sufixo."""
    for j in range(i, min(i + 1 + alcance, len(ls))):
        if j > i and parar(ls[j]):
            return None
        texto = rotulos.sub(" ", ls[j].texto) if rotulos else ls[j].texto
        if corrompido(texto):
            return None
        if m := _VALOR_FINAL.search(texto):
            if ambiguo(texto, m.start(2), m.group(2)):
                return None
            return dinheiro(m.group(2), negativo=m.group(1) is not None), ls[j]
    return None


def campo(valor: object, linha: Linha) -> Campo:
    return Campo(valor, linha.pagina, linha.texto, linha.confianca)  # type: ignore[arg-type]


def digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto)


@dataclass(frozen=True)
class TextoCorrido:
    """As linhas unidas por espaço, para frases que quebram (recibo); cada posição do texto
    volta para a sua linha (página e trecho da proveniência)."""

    texto: str
    inicios: list[int]
    ls: list[Linha]

    @classmethod
    def de(cls, ls: list[Linha]) -> TextoCorrido:
        inicios, pos = [], 0
        for linha in ls:
            inicios.append(pos)
            pos += len(linha.texto) + 1
        return cls(" ".join(linha.texto for linha in ls), inicios, ls)

    def indice(self, posicao: int) -> int:
        return max(0, bisect_right(self.inicios, posicao) - 1)

    def linha_em(self, posicao: int) -> Linha:
        return self.ls[self.indice(posicao)]

    def fim_da_linha(self, i: int) -> int:
        return self.inicios[i] + len(self.ls[i].texto)
