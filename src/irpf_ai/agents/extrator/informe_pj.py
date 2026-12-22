"""Comprovante de Rendimentos Pagos e de Imposto sobre a Renda Retido na Fonte (modelo da RFB).

Layout conhecido: quadros numerados (1. Fonte pagadora, 2. Beneficiário, 3. Tributáveis,
4. Isentos, 5. Tributação exclusiva...) e linhas ``01.`` a ``0n.`` com o valor no fim (ou na
linha seguinte, quando o rótulo quebra). A posição no quadro identifica o campo; o rótulo
pode variar entre emissores.
"""

from __future__ import annotations

import re
from decimal import Decimal

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    CPF_CRU,
    TOKEN_CPF,
    Linha,
    campo,
    digitos,
    valor_da_linha,
)
from irpf_ai.agents.extrator.modelos import Extracao
from irpf_ai.core.security import cnpj_valido

TIPO = "TD-INFORME-RENDIMENTOS-PJ"
TITULO = re.compile(r"COMPROVANTE DE RENDIMENTOS PAGOS E DE IMPOSTO SOBRE A RENDA RETID[OA]")

_QUADRO = re.compile(r"^([1-8])\s*[.\-\u2013)]?\s*[-\u2013]?\s*([A-Z][A-Z ,/()]+)")
_QUADROS = {
    "1": "FONTE PAGADORA",
    "2": "PESSOA FISICA BENEFICIARIA",
    "3": "RENDIMENTOS TRIBUTAVEIS",
    "4": "RENDIMENTOS ISENTOS",
    "5": "RENDIMENTOS SUJEITOS A TRIBUTACAO EXCLUSIVA",
    "6": "RENDIMENTOS RECEBIDOS ACUMULADAMENTE",
    "7": "INFORMACOES COMPLEMENTARES",
    "8": "RESPONSAVEL PELAS INFORMACOES",
}
_ITEM = re.compile(r"^(\d{2})\s*[.\-)]?\s+\S")
_ANO = re.compile(r"ANO[- ]CALENDARIO(?: DE)?:?\s*(\d{4})")
_NOME_EMPRESARIAL = re.compile(r"NOME EMPRESARIAL:?\s*(.*)$", re.IGNORECASE)

# (quadro, linha) → campo
CAMPOS: dict[tuple[str, str], str] = {
    ("3", "01"): "rendimentos_tributaveis",
    ("3", "02"): "contribuicao_previdenciaria",
    ("3", "03"): "previdencia_complementar",
    ("3", "04"): "pensao_alimenticia",
    ("3", "05"): "imposto_retido",
    ("4", "05"): "lucros_dividendos",
    ("5", "01"): "decimo_terceiro",
    ("5", "02"): "irrf_decimo_terceiro",
}
OBRIGATORIOS = ("ano_calendario", "fonte_cnpj", "beneficiario", "rendimentos_tributaveis",
                "imposto_retido")  # fmt: skip
NUMERICOS = tuple(CAMPOS.values())
IDENTIFICACAO = ("ano_calendario", "fonte_cnpj", "beneficiario")


def _quadro(linha: Linha) -> str | None:
    m = _QUADRO.match(linha.chave)
    if m and _QUADROS.get(m.group(1), "\0") in m.group(2):
        return m.group(1)
    return None


def _fronteira(linha: Linha) -> bool:
    return _quadro(linha) is not None or _ITEM.match(linha.texto) is not None


def extrair(ls: list[Linha], ext: Extracao) -> None:
    atual: str | None = None
    i = -1
    while (i := i + 1) < len(ls):
        linha = ls[i]
        if (q := _quadro(linha)) is not None:
            atual = q
            continue
        if "ano_calendario" not in ext.campos and (m := _ANO.search(linha.chave)):
            ext.campos["ano_calendario"] = campo(int(m.group(1)), linha)
        if (
            atual in (None, "1")
            and "fonte_cnpj" not in ext.campos
            and (m := re.search(CNPJ, linha.texto))
        ):
            ext.campos["fonte_cnpj"] = campo(digitos(m.group(0)), linha)
        if (
            atual == "1"
            and "fonte_nome" not in ext.campos
            and (m := _NOME_EMPRESARIAL.search(linha.texto))
        ):
            nome, origem = m.group(1).strip(), linha
            if not nome and i + 1 < len(ls) and _quadro(ls[i + 1]) is None:
                i += 1
                nome, origem = ls[i].texto, ls[i]
            if nome:
                ext.campos["fonte_nome"] = campo(nome, origem)
        if atual == "2" and "beneficiario" not in ext.campos:
            if m := TOKEN_CPF.search(linha.texto):
                ext.campos["beneficiario"] = campo(m.group(1), linha)
            elif CPF_CRU.search(linha.texto) and "CPF" in linha.chave:
                ext.revisar("CPF do beneficiário não pseudonimizado (dígito verificador inválido)")
        if atual in ("3", "4", "5") and (m := _ITEM.match(linha.texto)):
            nome_campo = CAMPOS.get((atual, m.group(1)))
            if nome_campo and nome_campo not in ext.campos:
                achado = valor_da_linha(ls, i, _fronteira)
                if achado is None:
                    ext.revisar(f"{nome_campo}: valor não encontrado na linha")
                else:
                    ext.campos[nome_campo] = campo(achado[0], achado[1])
                    i = ls.index(achado[1], i)


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Conferências em código: identificadores, coerência dos valores e ano-calendário."""
    for nome in OBRIGATORIOS:
        if nome not in ext.campos:
            ext.revisar(f"campo obrigatório ausente: {nome}")
    cnpj = ext.valor("fonte_cnpj")
    if isinstance(cnpj, str) and not cnpj_valido(cnpj):
        ext.revisar("CNPJ da fonte pagadora com dígito verificador inválido")
    ano = ext.valor("ano_calendario")
    if isinstance(ano, int) and ano_esperado is not None and ano != ano_esperado:
        ext.revisar("ano-calendário do documento diferente do informado na ingestão")
    valores = {n: ext.valor(n) for n in NUMERICOS}
    if any(isinstance(v, Decimal) and v < 0 for v in valores.values()):
        ext.revisar("valor negativo")
    pares = (("imposto_retido", "rendimentos_tributaveis"),
             ("irrf_decimo_terceiro", "decimo_terceiro"))  # fmt: skip
    for parcela, base in pares:
        p, b = valores.get(parcela), valores.get(base)
        if isinstance(p, Decimal) and isinstance(b, Decimal) and p > b:
            ext.revisar(f"{parcela} maior que {base}")
