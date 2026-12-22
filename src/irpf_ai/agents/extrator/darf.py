"""DARF pago: Documento de Arrecadação de Receitas Federais com autenticação/comprovante.

Layout conhecido: campos numerados do formulário (02 Período de apuração, 03 CPF ou CNPJ,
04 Código da receita, 05 Número de referência, 06 Data de vencimento, 07 Principal,
08 Multa, 09 Juros e/ou encargos, 10 Total) e a data de arrecadação da autenticação.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    CPF_CRU,
    DATA,
    TOKEN_CPF,
    Linha,
    campo,
    data_br,
    digitos,
    valor_da_linha,
)
from irpf_ai.agents.extrator.modelos import Extracao
from irpf_ai.core.security import cnpj_valido

TIPO = "TD-DARF"
TITULO = re.compile(r"DOCUMENTO DE ARRECADACAO DE RECEITAS FEDERAIS|\bDARF\b")

_NUMERADO = re.compile(r"^(0[2-9]|10)\s*[.\-)]?\s+(.*)$")
_ARRECADACAO = re.compile(rf"DATA (?:DE |DA )?ARRECADACAO:?\s*({DATA})")
_DATAS = {"02": "periodo_apuracao", "06": "data_vencimento"}
_VALORES = {"07": "valor_principal", "08": "multa", "09": "juros", "10": "valor_total"}
OBRIGATORIOS = ("periodo_apuracao", "contribuinte", "codigo_receita", "valor_principal",
                "valor_total", "data_arrecadacao")  # fmt: skip
NUMERICOS = ("valor_principal", "multa", "juros", "valor_total")
IDENTIFICACAO = ("contribuinte", "codigo_receita", "periodo_apuracao", "data_vencimento",
                 "data_arrecadacao")  # fmt: skip


def extrair(ls: list[Linha], ext: Extracao) -> None:
    i = -1
    while (i := i + 1) < len(ls):
        linha = ls[i]
        if "data_arrecadacao" not in ext.campos and (m := _ARRECADACAO.search(linha.chave)):
            ext.campos["data_arrecadacao"] = campo(data_br(m.group(1)), linha)
            continue
        m = _NUMERADO.match(linha.chave)
        if m is None:
            continue
        numero, resto = m.group(1), m.group(2)
        if numero in _DATAS and _DATAS[numero] not in ext.campos:
            if d := re.search(DATA, resto):
                ext.campos[_DATAS[numero]] = campo(data_br(d.group(0)), linha)
        elif numero == "03" and "contribuinte" not in ext.campos:
            if t := TOKEN_CPF.search(linha.texto):
                ext.campos["contribuinte"] = campo(t.group(1), linha)
            elif c := re.search(CNPJ, linha.texto):
                ext.campos["contribuinte"] = campo(digitos(c.group(0)), linha)
            elif CPF_CRU.search(linha.texto):
                ext.revisar("CPF do contribuinte não pseudonimizado (dígito verificador inválido)")
        elif numero == "04" and "codigo_receita" not in ext.campos:
            if c := re.search(r"(?<!\d)(\d{4})(?!\d)", resto):
                ext.campos["codigo_receita"] = campo(c.group(1), linha)
        elif numero in _VALORES and _VALORES[numero] not in ext.campos:
            achado = valor_da_linha(ls, i, lambda x: _NUMERADO.match(x.chave) is not None)
            if achado is None:
                ext.revisar(f"{_VALORES[numero]}: valor não encontrado na linha")
            else:
                ext.campos[_VALORES[numero]] = campo(achado[0], achado[1])
                i = ls.index(achado[1], i)


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    for nome in OBRIGATORIOS:
        if nome not in ext.campos:
            ext.revisar(f"campo obrigatório ausente: {nome}")
    contribuinte = ext.valor("contribuinte")
    if isinstance(contribuinte, str) and len(contribuinte) == 14 and not cnpj_valido(contribuinte):
        ext.revisar("CNPJ do contribuinte com dígito verificador inválido")
    principal, multa, juros, total = (ext.valor(n) for n in NUMERICOS)
    if all(isinstance(v, Decimal) for v in (principal, total)):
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
