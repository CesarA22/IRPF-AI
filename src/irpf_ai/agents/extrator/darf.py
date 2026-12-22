"""DARF pago: Documento de Arrecadação de Receitas Federais com autenticação/comprovante.

Layout conhecido: campos numerados do formulário (02 Período de apuração, 03 CPF ou CNPJ,
04 Código da receita, 05 Número de referência, 06 Data de vencimento, 07 Principal,
08 Multa, 09 Juros e/ou encargos, 10 Total) e a data de arrecadação da autenticação. Duas
vias idênticas no mesmo PDF passam; vias com valores diferentes vão para revisão.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    DATA,
    TOKEN_CPF,
    Linha,
    campo,
    data_br,
    digitos,
    valor_da_linha,
)
from irpf_ai.agents.extrator.modelos import Dinheiro, Extracao, PseudonimoOuCnpj

TIPO = "TD-DARF"
TITULO = re.compile(r"DOCUMENTO DE ARRECADACAO DE RECEITAS FEDERAIS|\bDARF\b")

# Marcadores 01 a 11 (01 e 11 só delimitam): "07 VALOR", "08.VALOR", "09 - Valor".
_NUMERADO = re.compile(r"^(0[1-9]|1[01])(?:\s*[.\-)]\s*|\s+)(?=[^\d\s])(.*)$")
# Números que são do rótulo do formulário (Decreto-Lei 1.025/1969), nunca do valor.
_ROTULOS_NUMERICOS = re.compile(r"DL\s*-?\s*1\.025/69:?", re.IGNORECASE)
_ARRECADACAO = re.compile(r"DATA (?:DE |DA )?ARRECADACAO:?\s*(\S*)")
_DATAS = {"02": "periodo_apuracao", "06": "data_vencimento"}
_VALORES = {"07": "valor_principal", "08": "multa", "09": "juros", "10": "valor_total"}
NUMERICOS = ("valor_principal", "multa", "juros", "valor_total")
IDENTIFICACAO = ("contribuinte", "codigo_receita", "periodo_apuracao", "data_vencimento",
                 "data_arrecadacao")  # fmt: skip


class Esquema(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    periodo_apuracao: date
    contribuinte: PseudonimoOuCnpj
    codigo_receita: Annotated[str, Field(pattern=r"^\d{4}$")]
    data_vencimento: date
    valor_principal: Dinheiro
    multa: Dinheiro | None = None
    juros: Dinheiro | None = None
    valor_total: Dinheiro
    data_arrecadacao: date


def _marcador(linha: Linha) -> bool:
    return _NUMERADO.match(linha.chave) is not None


def _data(ext: Extracao, nome: str, texto: str, linha: Linha) -> None:
    achada = re.search(DATA, texto)
    data = data_br(achada.group(0)) if achada else None
    if data is None:
        ext.revisar(f"{nome}: data ilegível")
    else:
        ext.registrar(nome, campo(data, linha))


def extrair(ls: list[Linha], ext: Extracao) -> None:
    i = -1
    while (i := i + 1) < len(ls):
        linha = ls[i]
        if m := _ARRECADACAO.search(linha.chave):
            _data(ext, "data_arrecadacao", linha.chave[m.start() :], linha)
            continue
        m = _NUMERADO.match(linha.chave)
        if m is None:
            continue
        numero, resto = m.group(1), m.group(2)
        if numero in _DATAS:
            _data(ext, _DATAS[numero], resto, linha)
        elif numero == "03":
            if t := TOKEN_CPF.search(linha.texto):
                ext.registrar("contribuinte", campo(t.group(1), linha))
            elif c := re.search(CNPJ, linha.texto):
                ext.registrar("contribuinte", campo(digitos(c.group(0)), linha))
        elif numero == "04":
            if c := re.search(r"(?<!\d)(\d{4})(?!\d)", resto):
                ext.registrar("codigo_receita", campo(c.group(1), linha))
        elif numero in _VALORES:
            achado = valor_da_linha(ls, i, _marcador, rotulos=_ROTULOS_NUMERICOS)
            if achado is None:
                ext.revisar(f"{_VALORES[numero]}: valor não encontrado na linha")
            else:
                ext.registrar(_VALORES[numero], campo(achado[0], achado[1]))
                i = ls.index(achado[1], i)


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Coerência, em código (o schema já conferiu tipos, formatos e obrigatórios)."""
    principal, multa, juros, total = (ext.valor(n) for n in NUMERICOS)
    # Cada parcela contra o total impresso: a soma não pode "fechar" com um valor truncado.
    if isinstance(principal, Decimal) and principal == 0:
        ext.revisar("valor principal zerado")
    if isinstance(total, Decimal):
        for nome, v in zip(NUMERICOS[:3], (principal, multa, juros), strict=True):
            if isinstance(v, Decimal) and v > total:
                ext.revisar(f"{nome} maior que o valor total")
    if isinstance(principal, Decimal) and isinstance(total, Decimal):
        soma = sum((v for v in (principal, multa, juros) if isinstance(v, Decimal)), Decimal(0))
        if soma != total:
            ext.revisar("valor total diferente de principal + multa + juros")
    periodo, vencimento = ext.valor("periodo_apuracao"), ext.valor("data_vencimento")
    pago = ext.valor("data_arrecadacao")
    if isinstance(periodo, date):
        if ano_esperado is not None and periodo.year != ano_esperado:
            ext.revisar("período de apuração fora do ano-calendário")
        if isinstance(vencimento, date) and vencimento < periodo:
            ext.revisar("vencimento anterior ao período de apuração")
        if isinstance(pago, date) and pago < periodo:
            ext.revisar("arrecadação anterior ao período de apuração")
