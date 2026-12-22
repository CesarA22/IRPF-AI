"""Informe de rendimentos financeiros (banco ou corretora), no modelo de quadros mais comum.

Quadros: 1 Saldos em 31/12 (uma linha por produto, com o saldo do ano anterior e o do ano,
e a linha ``Total``), 2 Rendimentos isentos e não tributáveis, 3 Rendimentos sujeitos à
tributação exclusiva/definitiva (rendimento líquido e IRRF). O total impresso confere a soma
das linhas: se não bater, revisão. Número de conta não é extraído (não serve ao IRPF e é dado
pessoal).
"""

from __future__ import annotations

import re
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    DINHEIRO,
    TOKEN_CPF,
    Linha,
    ambiguo,
    campo,
    chave,
    digitos,
    dinheiro,
)
from irpf_ai.agents.extrator.modelos import Ano, Cnpj, Dinheiro, Extracao, Pseudonimo, Texto

TIPO = "TD-INFORME-FINANCEIRO"
TITULO = re.compile(r"INFORME DE RENDIMENTOS FINANCEIROS")

_QUADRO = re.compile(r"^([1-3])\s*[.\-)]?\s*-?\s*(SALDOS|RENDIMENTOS ISENTOS|RENDIMENTOS SUJEITOS)")
_ANO = re.compile(r"ANO[- ]CALENDARIO(?: DE)?:?\s*(\d{4})")
_INSTITUICAO = re.compile(rf"INSTITUI[CÇ][AÃ]O:?\s*(.+?)\s+CNPJ:?\s*({CNPJ})", re.IGNORECASE)
_VALOR = rf"(-)?\s*(?:R\$\s*)?({DINHEIRO})"
_DOIS_VALORES = re.compile(rf"^(.+?)\s+{_VALOR}\s+{_VALOR}$")
_UM_VALOR = re.compile(rf"^(.+?)\s+{_VALOR}$")
_IRRF = re.compile(r"IMPOSTO (?:DE|SOBRE A) RENDA RETIDO|\bIRRF\b")
_DINAMICO = re.compile(r"^(?:saldo:[a-z0-9_]+|saldo_total):(?:anterior|atual)$")

IDENTIFICACAO = ("ano_calendario", "fonte_cnpj", "beneficiario")
FIXOS_NUMERICOS = ("rendimentos_isentos", "rendimentos_exclusivos", "irrf")


class Esquema(BaseModel):
    """Fixos no schema estrito; os saldos por produto (``saldo:<produto>:<ano>``) são
    conferidos em ``validar`` (o nome depende do produto)."""

    model_config = ConfigDict(strict=True, extra="allow")

    ano_calendario: Ano
    fonte_cnpj: Cnpj
    fonte_nome: Texto | None = None
    beneficiario: Pseudonimo
    rendimentos_isentos: Dinheiro | None = None
    rendimentos_exclusivos: Dinheiro | None = None
    irrf: Dinheiro | None = None


def chave_produto(nome: str) -> str:
    """Sem acento e em minúsculas: "Poupança" → "poupanca" (o OCR e a NFKC não mudam a chave)."""
    return re.sub(r"[^a-z0-9]+", "_", chave(nome).lower()).strip("_")


def _valor(m: re.Match[str], sinal: int, numero: int) -> Decimal:
    return dinheiro(m.group(numero), negativo=m.group(sinal) is not None)


def extrair(ls: list[Linha], ext: Extracao) -> None:
    atual: str | None = None
    somas = {"anterior": Decimal(0), "atual": Decimal(0)}
    isentos, exclusivos = Decimal(0), Decimal(0)
    primeira_exclusiva: Linha | None = None
    for linha in ls:
        if (m := _DOIS_VALORES.match(linha.texto) or _UM_VALOR.match(linha.texto)) and any(
            ambiguo(linha.texto, m.start(g), m.group(g))
            for g in range(3, (m.lastindex or 0) + 1, 2)
            if m.group(g)
        ):
            ext.revisar("valor com separador de milhar ambíguo")
            continue
        if m := _QUADRO.match(linha.chave):
            atual = m.group(1)
            continue
        if m := _ANO.search(linha.chave):
            ext.registrar("ano_calendario", campo(int(m.group(1)), linha))
        if m := _INSTITUICAO.search(linha.texto):
            ext.registrar("fonte_nome", campo(m.group(1).strip(), linha))
            ext.registrar("fonte_cnpj", campo(digitos(m.group(2)), linha))
        if atual is None and "CPF" in linha.chave and (m := TOKEN_CPF.search(linha.texto)):
            ext.registrar("beneficiario", campo(m.group(1), linha))
        if atual == "1" and (m := _DOIS_VALORES.match(linha.texto)):
            rotulo = m.group(1).strip()
            anterior, atual_ = _valor(m, 2, 3), _valor(m, 4, 5)
            if rotulo.upper().startswith("TOTAL"):
                if (somas["anterior"], somas["atual"]) != (anterior, atual_):
                    ext.revisar("saldos: soma dos produtos difere do total impresso")
                ext.registrar("saldo_total:anterior", campo(anterior, linha))
                ext.registrar("saldo_total:atual", campo(atual_, linha))
            else:
                produto = chave_produto(rotulo)
                ext.registrar(f"saldo:{produto}:anterior", campo(anterior, linha))
                ext.registrar(f"saldo:{produto}:atual", campo(atual_, linha))
                somas["anterior"] += anterior
                somas["atual"] += atual_
        elif atual == "2" and (m := _UM_VALOR.match(linha.texto)):
            valor = _valor(m, 2, 3)
            if m.group(1).upper().startswith("TOTAL"):
                if valor != isentos:
                    ext.revisar("rendimentos isentos: soma difere do total impresso")
                ext.registrar("rendimentos_isentos", campo(valor, linha))
            else:
                isentos += valor
        elif atual == "3" and (m := _UM_VALOR.match(linha.texto)):
            valor = _valor(m, 2, 3)
            if _IRRF.search(linha.chave):
                ext.registrar("irrf", campo(valor, linha))
            elif m.group(1).upper().startswith("TOTAL"):
                ext.registrar("rendimentos_exclusivos", campo(valor, linha))
            else:
                exclusivos += valor
                primeira_exclusiva = primeira_exclusiva or linha
    impresso = ext.valor("rendimentos_exclusivos")
    if impresso is None and primeira_exclusiva is not None:
        ext.registrar("rendimentos_exclusivos", campo(exclusivos, primeira_exclusiva))
    elif (
        isinstance(impresso, Decimal) and primeira_exclusiva is not None and impresso != exclusivos
    ):
        ext.revisar("rendimentos exclusivos: soma difere do total impresso")


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Saldos por produto (fora do schema fixo) e coerência; o schema já conferiu o resto."""
    for nome in [n for n in ext.campos if n.startswith("saldo")]:
        valor = ext.campos[nome].valor
        if not _DINAMICO.match(nome) or not isinstance(valor, Decimal):
            ext.campos.pop(nome)
            ext.revisar(f"{nome}: tipo ou formato inválido")
        elif valor < 0:
            ext.revisar(f"{nome}: valor negativo")
    extras = set(ext.campos) - set(Esquema.model_fields)
    for nome in sorted(e for e in extras if not e.startswith("saldo")):
        ext.campos.pop(nome)
        ext.revisar(f"{nome}: campo fora do schema do tipo")
    if not any(n.startswith("saldo:") for n in ext.campos):
        ext.revisar("nenhum saldo em 31/12 encontrado")
    ano = ext.valor("ano_calendario")
    if isinstance(ano, int) and ano_esperado is not None and ano != ano_esperado:
        ext.revisar("ano-calendário do documento diferente do informado na ingestão")
