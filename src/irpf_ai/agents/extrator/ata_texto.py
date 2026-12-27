"""O texto da ata (#222): as linhas, as frases e os segmentos em que cada frase é lida.

A ata é texto livre, e a lista do que pode mudar o sentido de uma frase não tem fim ("quase
aprovada", "o relatório referente à ..."). Por isso a leitura não procura palavras perigosas. Ela
reconhece a frase inteira, um segmento por vez ("por unanimidade", "no valor de R$ X", "a serem
pagos em ..."). Cada segmento tem um começo próprio e só aceita as palavras dele. Se sobra uma
palavra, a frase não foi entendida, e nada nela é dado como certo.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from datetime import date
from functools import cached_property

from irpf_ai.agents.extrator.leitura import DINHEIRO

# ------------------------------------------------------------------ segmentos

_LIGACAO = r"A|O|AS|OS|AOS?|E|D[EOA]S?|EM|N[OA]S?|COM|POR|PEL[OA]S?|PARA|ATE"


def segmento(
    comeco: str, palavras: str = "", *outros: str, exige: bool = False, liga: str = _LIGACAO
) -> str:
    """Um segmento: como começa, e as palavras e os números que podem vir depois (``exige``: ao menos
    um). As de ligação só contam com um deles em seguida. Cada pedaço é indivisível (``(?>``): o que
    pode ser lido de mais de um jeito dobraria o tempo a cada repetição."""
    aceitos = "|".join(rf"{p}(?!\w)" for p in [*palavras.split(), *outros])
    depois = rf"(?>[ ,/]+(?>(?:{liga}) )*+(?:{aceitos})){'++' if exige else '*+'}"
    return rf"(?>(?:{comeco})(?!\w)){depois if aceitos else ''}"


def um_de(**segmentos: str) -> re.Pattern[str]:
    """Qualquer destes, na ordem. O nome do que foi lido fica em ``lastgroup``."""
    return re.compile("|".join(f"(?P<{nome}>{s})" for nome, s in segmentos.items()))


_ENTRE_SEGMENTOS = re.compile(  # "; e", ": ", " - "; e o ponto, antes de outro item da lista
    r"(?:[ ,;:\u2013\u2014-]|\bE(?:/OU)?\b|\.(?= \(?(?:[A-Z]|[IVX]+|\d{1,2})[.)]))*+"
)


def segmentos(
    t: str, inicio: int, fim: int, padrao: re.Pattern[str]
) -> tuple[list[re.Match[str]], int]:
    """Os segmentos lidos em seguida, e onde a leitura parou: em ``fim``, tudo foi entendido."""
    lidos: list[re.Match[str]] = []
    while True:
        entre = _ENTRE_SEGMENTOS.match(t, inicio, fim)
        inicio = entre.end() if entre else inicio
        m = padrao.match(t, inicio, fim) if inicio < fim else None
        if m is None or m.end() == inicio:
            return lidos, inicio
        lidos.append(m)
        inicio = m.end()


# ------------------------------------------------------------------ números, dinheiro e datas

MESES = "JANEIRO FEVEREIRO MARCO ABRIL MAIO JUNHO JULHO AGOSTO SETEMBRO OUTUBRO NOVEMBRO DEZEMBRO"
_MES = {nome: n for n, nome in enumerate(MESES.split(), start=1)}
_UNIDADES = (
    "ZERO UM DOIS TRES QUATRO CINCO SEIS SETE OITO NOVE DEZ ONZE DOZE TREZE QUATORZE QUINZE "
    "DEZESSEIS DEZESSETE DEZOITO DEZENOVE VINTE"
)
_NUMERO = {nome: n for n, nome in enumerate(_UNIDADES.split())}
_NUMERO |= {"PRIMEIRO": 1, "CATORZE": 14, "TRINTA": 30, "MIL": 1000}
_PALAVRA = rf"(?:{'|'.join(_NUMERO)})\b"
_EXTENSO = rf"{_PALAVRA}(?: (?:E )?{_PALAVRA})*"
_NUMERAIS = (
    "UMA DUAS QUARENTA CINQUENTA SESSENTA SETENTA OITENTA NOVENTA CEM CENTO DUZENT[OA]S "
    "TREZENT[OA]S QUATROCENT[OA]S QUINHENT[OA]S SEISCENT[OA]S SETECENT[OA]S OITOCENT[OA]S "
    "NOVECENT[OA]S MILHAO MILHOES BILHAO BILHOES"
)
_DE_NUMERO = "|".join([*_NUMERO, *_NUMERAIS.split(), "REA(?:L|IS)", "CENTAVOS?", "DE", "E", "POR"])
POR_EXTENSO = (  # "(setenta mil reais)", e não "(por sócio)"
    rf"(?: ?\((?>(?:(?:{_DE_NUMERO}|DIAS|HORAS|PARCELAS)\b|\d{{1,3}}\b)[ ,]*)+\))"
)
REAIS = rf"(?:R\$ ?)+(?:{DINHEIRO})(?!\d| MIL\b| MILH){POR_EXTENSO}?"
QUANTOS = rf"(?:\d{{1,3}}|{_PALAVRA}|UMA|DUAS){POR_EXTENSO}?"

_ENTRE_PARENTESES = r"(?: ?\([^)]*\))?,?"  # "20 dias (vinte), do mês de dezembro (12), do ano de"
DATA = re.compile(
    rf"(?<![\w/.])(?:(\d{{1,2}})[/.-](\d{{1,2}})[/.-](20\d\d)"
    rf"|(\d{{1,2}}|{_EXTENSO})[O°]?{_ENTRE_PARENTESES}(?: DIAS?{_ENTRE_PARENTESES} DO MES)?"
    rf" DE ({'|'.join(_MES)}){_ENTRE_PARENTESES} (?:DE|DO ANO DE) (20\d\d|{_EXTENSO}))(?!\d)"
)
# O ano de um período ("2025", "31/12/2025", "12/2025" ou "DEZEMBRO/2025"), e o dia antes do mês ou o
# número do trimestre: em "janeiro de 26", o 26 é o ano
ANO = rf"(?:(?:\d{{1,2}}[/.-]){{1,2}}|(?:{MESES.replace(' ', '|')})/)?20\d\d(?!/|[.,-]\d)"
DIA = (
    rf"\d{{1,2}}[O°]?(?= (?:(?:A|E|ATE) \d{{1,2}} )?DE (?:{'|'.join(_MES)})\b"
    r"| (?:BI|TRI|SE)MESTRE\b| (?:PRIMEIROS )?MESES\b)"
)


def _inteiro(texto: str) -> int:
    """``22``, ``VINTE E DOIS`` ou ``DOIS MIL E VINTE E CINCO``."""
    if texto.isdigit():
        return int(texto)
    total = 0
    for palavra in texto.split():
        n = _NUMERO.get(palavra, 0)  # o "E" não soma
        total = total * n if n == 1000 else total + n
    return total


def data(m: re.Match[str]) -> date | None:
    """A de um trecho lido por ``DATA``. ``None`` se ela não existe."""
    dia, mes, ano = m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)
    try:
        lida = date(_inteiro(ano), _MES.get(mes) or int(mes), _inteiro(dia))
    except ValueError:  # 31 de fevereiro
        return None
    return lida if lida.year >= 2000 else None


# ------------------------------------------------------------------ frases


def _sem_antes(termos: str) -> str:
    """Nenhuma destas palavras logo antes (cada uma tem largura fixa, como o ``re`` pede)."""
    return "".join(rf"(?<!\b{p})" for p in termos.split())


ITEM = (  # "(ii)", "2.", "3.1.", "b)", "IV -"
    r"(?:\(?(?:[IVX]{1,4}|[A-Z]|\d{1,2}(?:\.\d{1,2})*)\)|(?:[IVX]{1,4}|[A-Z]|\d{1,2}(?:\.\d{1,2})*)"
    r"(?:\.(?= )| (?=[\u2013-]))|\d{1,2}(?:\.\d{1,2})+(?= ))"
)
# O ";" só fecha a frase antes de outro item ou de outra decisão: "2024; 2025; e 2026" é uma frase só
_OUTRA_DECISAO = (
    rf"(?:$|(?: E,?)?(?: POR FIM,?)? (?:{ITEM}(?! ?(?:D[EO]S?|EM|N[OA]S?|ATE)? ?(?:EXERCICIO )?\d)"
    r"|(?:FIC(?:A|AM|OU|ARAM)|FO(?:I|RAM)|NAO|TAMBEM|OS? SOCI|AS? SOCI|OS? ACIONISTA|NADA MAIS"
    r"|(?:APROV|AUTORIZ|DELIBER|DECID|RESOLV|RATIFIC|REJEIT|REPROV|CANCEL|REVOG|RETIRAD|SUSPENS"
    r"|ADIAD|ELEI|ELEG|REELEI)[A-Z]*)\b))"
)
# Não fecham a frase o ponto de uma abreviatura ("na sede da Lúmen Ltda. e ...") nem o de um item
# ("1. Aprovar ..."). O nome de uma seção fecha: "ORDEM DO DIA 1. Contas 2. Lucros DELIBERAÇÕES 1. ..."
_PONTO = (
    _sem_antes("AV DR DRA SR SRA SRS LTDA CIA ART ARTS NO ROD JR CONJ APTO")
    # nem as iniciais de um nome, "S.A." e "n.", mas sim o da "sócia B."
    + r"(?:(?<!\b[A-Z])|(?<=SOCI[OA] [A-Z])|(?<=ISTA [A-Z]))(?<!\s\d)(?<!\s\d\d)\.(?=\s|$)"
)
_FIM = (
    rf"(?:;(?={_OUTRA_DECISAO})|{_PONTO}| (?=(?:ORDEM DO DIA|PAUTA|DELIBERAC(?:AO|OES)|PRESENCAS?"
    r"|CONVOCACAO"
    r"|MESA|DATA|ENCERRAMENTO)(?: ?:| \d+[.)] )))"
)
NA_FRASE = rf"(?:(?!{_FIM}).)"
PONTO_FINAL, _FIM_DA_FRASE = re.compile(_PONTO), re.compile(_FIM)
_MAIOR_FRASE = 1000  # num texto sem pontos, cada citação lê só o que está perto dela


class Texto(str):
    """O texto corrido da ata, sem acento e em maiúsculas, com as linhas e as frases dele."""

    linhas: list[int]  # onde cada uma começa
    corpo: int = 0  # onde acaba o que a abertura leu (o cabeçalho não tem ponto final)

    @classmethod
    def de(cls, texto: str, linhas: list[int]) -> Texto:
        t = cls(texto)
        t.linhas = linhas
        return t

    @cached_property
    def comecos(self) -> frozenset[int]:
        return frozenset([0, *self.linhas])

    def linha(self, posicao: int) -> int:
        """Onde começa a linha desta posição."""
        i = bisect_right(self.linhas, posicao)
        return self.linhas[i - 1] if i else 0

    def quebra(self, inicio: int, fim: int) -> bool:
        """Uma linha começa entre estas duas posições."""
        return bisect_right(self.linhas, inicio) < bisect_left(self.linhas, fim)

    def linhas_entre(self, inicio: int, fim: int) -> list[int]:
        return self.linhas[bisect_right(self.linhas, inicio) : bisect_left(self.linhas, fim)]

    @cached_property
    def _fins(self) -> list[re.Match[str]]:
        return [*_FIM_DA_FRASE.finditer(self)]

    def comeco(self, posicao: int) -> int:
        """Onde começa a frase desta posição."""
        i = bisect_right(self._fins, posicao, key=lambda m: m.end())
        inicio = max(self._fins[i - 1].end() if i else 0, posicao - _MAIOR_FRASE)
        return max(inicio, self.corpo) if self.corpo <= posicao else inicio

    def fim(self, posicao: int) -> int:
        i = bisect_left(self._fins, posicao, key=lambda m: m.start())
        fim = self._fins[i].start() if i < len(self._fins) else len(self)
        return min(fim, posicao + _MAIOR_FRASE)

    def frases(self, inicio: int, fim: int) -> Iterator[str]:
        """As que começam depois de ``inicio`` e antes de ``fim``."""
        while (inicio := self.fim(inicio) + 1) < min(fim, len(self)):
            yield self[inicio : self.fim(inicio)]
