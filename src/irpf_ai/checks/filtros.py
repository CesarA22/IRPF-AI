"""Limite numérico pedido na pergunta x linhas da resposta (camada 1, ADR 0002 seção 6).

"Quem tem mais que três jurisdições?" pede um filtro. Se a ferramenta devolveu linhas que não o
satisfazem (ex.: um ranking com 1, 1 e 0 jurisdições), a resposta está errada mesmo com toda
citação válida. Aqui, em código e nunca no LLM:

1. `extrair_filtros`: converte os comparadores explícitos ("mais de/que", "acima de", "pelo
   menos", "no mínimo", "menos de/que", "abaixo de", "até", "no máximo", "maior/menor que")
   seguidos de número em dígitos ("10", "1.000", "1,5 milhão", "R$ 500 mil") ou por extenso
   ("três", "vinte e cinco", "cem", "dois mil") e reconhece a métrica da frase.
2. `quantificadores_soltos`: comparadores que NÃO viraram filtro ("mais de alguns ativos").
3. `conferir`: cada linha que a resposta mostra precisa satisfazer cada filtro.

Quem usa (o agente) abstém se houver quantificador solto, violação ou filtro sem coluna para
conferir. "os 3 mais complexos" é top N, não filtro.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import JsonValue

Operador = Literal[">", ">=", "<", "<="]

_OPERADORES: tuple[tuple[str, Operador], ...] = (
    (r"mais (?:do )?que|mais de|acima de|superior a|maior(?:es)? (?:do )?que", ">"),
    (r"pelo menos|no minimo", ">="),
    (r"menos (?:do )?que|menos de|abaixo de|inferior a|menor(?:es)? (?:do )?que", "<"),
    (r"no maximo|ate", "<="),
)
_COMPARADOR = "|".join(p for p, _ in _OPERADORES)

_UNIDADES = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13,
    "catorze": 14, "quatorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17,
    "dezoito": 18, "dezenove": 19, "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50,
    "sessenta": 60, "setenta": 70, "oitenta": 80, "noventa": 90, "cem": 100, "cento": 100,
}  # fmt: skip
_PALAVRA = r"(?:" + "|".join(sorted(_UNIDADES, key=len, reverse=True)) + r")"
_EXTENSO = rf"{_PALAVRA}(?:\s+e\s+{_PALAVRA})*(?:\s+mil)?|mil"
_DIGITOS = r"\d[\d.]*(?:,\d+)?"
_ESCALAS = {"mil": Decimal(1000), "milhao": Decimal(10**6), "milhoes": Decimal(10**6),
            "bilhao": Decimal(10**9), "bilhoes": Decimal(10**9)}  # fmt: skip

_FILTRO = re.compile(
    rf"\b(?P<op>{_COMPARADOR})\s+(?P<moeda>r\$\s*)?"
    rf"(?P<num>{_DIGITOS}|\b(?:{_EXTENSO})\b)\s*"
    r"(?P<escala>milhao|milhoes|bilhao|bilhoes|mil)?\b\s*(?:de\s+)?(?P<resto>[a-z ]{0,40})"
)
# Comparador seguido de qualquer coisa: se não virou filtro, é quantificador solto.
_QUANTIFICADOR = re.compile(rf"\b(?P<op>{_COMPARADOR})\b\s+(?P<seguinte>\S+)")
_ANO = re.compile(r"^(?:19|20)\d\d$")

# Mapa explícito SUBSTANTIVO quantificado -> colunas das linhas que o medem (ordem de
# preferência). Mais específicos primeiro ("itens no exterior" antes de "itens"). Substantivo
# sem métrica própria mapeia para () e a resposta abstém: nunca se aproxima um limite de
# "imóveis" pelo total de ativos (#52).
_SEM_METRICA: tuple[tuple[str, str], ...] = (
    (r"\bimove(?:is|l)\b", "imóveis"),
    (r"\bcontas?\b", "contas"),
    (r"\bacoes\b|\bacao\b", "ações"),
    (r"\bquotas?\b|\bparticipac", "participações"),
    (r"\bempresas?\b", "empresas"),
)
_METRICAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\bitens? no exterior|\bno exterior", ("n_itens_exterior",)),
    (r"\bjurisdi|\bpaises\b|\bpais\b", ("jurisdicoes",)),
    (r"\boperac|\bfamil", ("operacoes_familiares",)),
    (r"\bnaturez|\bfatos?\b", ("naturezas_fatos",)),
    (r"\btipos?\b", ("diversidade_tipos",)),
    (r"\bativos? e passivos?|\bitens?\b", ("n_ativos_passivos", "n_itens")),
    (r"\bpassivos?\b|\bdividas?\b", ("n_passivos",)),
    # Só o total de ativos. Contagem por tipo ("imóveis", "contas", "ações") não tem coluna:
    # o limite fica sem conferência e a resposta abstém (nunca mede imóvel por total de ativos).
    (r"\bativos?\b|\bbens\b", ("n_ativos",)),
    (r"\bdossies?\b|\bcontribuintes?\b", ("n_contribuintes",)),
    (r"\breais\b|\bvolume\b|\bpatrimoni", ("volume_patrimonial",)),
)


@dataclass(frozen=True, slots=True)
class FiltroNumerico:
    trecho: str  # como aparece na pergunta (sem acento), para a trilha e a abstenção
    operador: Operador
    valor: Decimal
    colunas: tuple[str, ...]  # vazio: o substantivo não tem métrica (a resposta abstém)
    substantivo: str = ""  # o que foi quantificado, para dizer na abstenção

    def satisfeito_por(self, valor: Decimal) -> bool:
        match self.operador:
            case ">":
                return valor > self.valor
            case ">=":
                return valor >= self.valor
            case "<":
                return valor < self.valor
            case "<=":
                return valor <= self.valor


def sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def _digitos(bruto: str) -> Decimal | None:
    """`10`, `1.000.000`, `1,5` (formato brasileiro)."""
    try:
        return Decimal(bruto.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def numeral(texto: str) -> Decimal | None:
    """Dígitos ou número por extenso: "três" = 3, "vinte e cinco" = 25, "dois mil" = 2000."""
    texto = sem_acento(texto).strip()
    if texto[:1].isdigit():
        return _digitos(texto)
    palavras = texto.split()
    multiplicador = 1
    if palavras and palavras[-1] == "mil":
        multiplicador = 1000
        palavras = palavras[:-1]
        if not palavras:
            return Decimal(1000)
    partes = [p for p in palavras if p != "e"]
    if not partes or any(p not in _UNIDADES for p in partes):
        return None
    return Decimal(sum(_UNIDADES[p] for p in partes) * multiplicador)


def extrair_filtros(pergunta: str) -> list[FiltroNumerico]:
    texto = sem_acento(pergunta)
    filtros = []
    for m in _FILTRO.finditer(texto):
        if m["op"] == "ate" and _ANO.match(m["num"]):
            continue  # "até 2025" é data, não limite
        numero = numeral(m["num"])
        if numero is None:
            continue
        if m["escala"]:
            numero *= _ESCALAS[m["escala"]]
        operador = next(op for padrao, op in _OPERADORES if re.fullmatch(padrao, m["op"]))
        substantivo = (m["resto"].split() or ["esse item"])[0]
        if m["moeda"]:
            colunas: tuple[str, ...] = ("volume_patrimonial",)
            substantivo = "reais"
        elif sem := next((nome for p, nome in _SEM_METRICA if re.search(p, m["resto"])), None):
            colunas, substantivo = (), sem
        else:
            colunas = next((c for p, c in _METRICAS if re.search(p, m["resto"])), ())
        filtros.append(FiltroNumerico(m.group(0).strip(), operador, numero, colunas, substantivo))
    return filtros


def quantificadores_soltos(pergunta: str) -> list[str]:
    """Comparadores da pergunta que não viraram filtro ("mais de alguns ativos").

    "até" só conta quando vem com número (dígito ou por extenso) que não seja ano.
    """
    texto = sem_acento(pergunta)
    convertidos = {m.start() for m in _FILTRO.finditer(texto)}
    soltos = []
    for m in _QUANTIFICADOR.finditer(texto):
        if m.start() in convertidos:
            continue
        seguinte = m["seguinte"]
        if m["op"] == "ate":
            numero = re.match(rf"{_DIGITOS}|{_PALAVRA}\b", seguinte)
            if numero is None or _ANO.match(seguinte):
                continue
        soltos.append(f"{m['op']} {seguinte}")
    return soltos


@dataclass(frozen=True, slots=True)
class Conferencia:
    filtro: FiltroNumerico
    coluna: str | None  # None: nenhuma coluna das linhas mede a métrica do filtro
    violacoes: tuple[str, ...]  # identificação das linhas que não satisfazem

    @property
    def ok(self) -> bool:
        return self.coluna is not None and not self.violacoes


def _rotulo(linha: Mapping[str, JsonValue], indice: int) -> str:
    for chave in ("dossie", "tipo_codigo", "codigo", "item_id"):
        valor = linha.get(chave)
        if isinstance(valor, str):
            return valor
    return f"linha {indice}"


def _valor(bruto: JsonValue) -> Decimal | None:
    if isinstance(bruto, bool) or bruto is None:
        return None
    if isinstance(bruto, int | float):
        return Decimal(str(bruto))
    if isinstance(bruto, str):
        try:
            return Decimal(bruto)
        except InvalidOperation:
            return None
    return None


def conferir(
    filtros: Sequence[FiltroNumerico], linhas: Sequence[Mapping[str, JsonValue]]
) -> list[Conferencia]:
    """Confere cada filtro em cada linha mostrada na resposta (comparação em Decimal)."""
    conferencias = []
    for filtro in filtros:
        coluna = next(
            (c for c in filtro.colunas if linhas and all(c in linha for linha in linhas)), None
        )
        if coluna is None:
            conferencias.append(Conferencia(filtro, None, ()))
            continue
        violacoes = []
        for i, linha in enumerate(linhas):
            valor = _valor(linha[coluna])
            if valor is None or not filtro.satisfeito_por(valor):
                violacoes.append(_rotulo(linha, i))
        conferencias.append(Conferencia(filtro, coluna, tuple(violacoes)))
    return conferencias
