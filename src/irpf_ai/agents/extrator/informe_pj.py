"""Comprovante de Rendimentos Pagos e de Imposto sobre a Renda Retido na Fonte (modelo da RFB).

Layout conhecido: quadros numerados (1. Fonte pagadora, 2. Beneficiário, 3. Tributáveis,
4. Isentos, 5. Tributação exclusiva...) e linhas ``01.`` a ``0n.`` com o valor no fim (ou numa
das seguintes, quando o rótulo quebra). A posição no quadro identifica o campo; o rótulo
pode variar entre emissores.
"""

from __future__ import annotations

import re
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator.leitura import CNPJ, TOKEN_CPF, Linha, campo, digitos, valor_da_linha
from irpf_ai.agents.extrator.modelos import Ano, Cnpj, Dinheiro, Extracao, Pseudonimo, Texto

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
# "01." "01 -" "01)" "02.Contribuição": dois dígitos, separador (ou espaço) e texto. Nunca
# dinheiro ("10,00", "10.000,00") nem data ("05/03/2025").
_ITEM = re.compile(r"^(\d{2})(?:\s*[.\-)]\s*|\s+)(?=[^\d\s])")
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
NUMERICOS = tuple(CAMPOS.values())
IDENTIFICACAO = ("ano_calendario", "fonte_cnpj", "beneficiario")


class Esquema(BaseModel):
    """Schema estrito: tipos exatos (Decimal, não int), formatos e obrigatórios."""

    model_config = ConfigDict(strict=True, extra="forbid")

    ano_calendario: Ano
    fonte_cnpj: Cnpj
    fonte_nome: Texto | None = None
    beneficiario: Pseudonimo
    rendimentos_tributaveis: Dinheiro
    contribuicao_previdenciaria: Dinheiro | None = None
    previdencia_complementar: Dinheiro | None = None
    pensao_alimenticia: Dinheiro | None = None
    imposto_retido: Dinheiro
    lucros_dividendos: Dinheiro | None = None
    decimo_terceiro: Dinheiro | None = None
    irrf_decimo_terceiro: Dinheiro | None = None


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
        if m := _ANO.search(linha.chave):
            ext.registrar("ano_calendario", campo(int(m.group(1)), linha))
        if atual in (None, "1") and (m := re.search(CNPJ, linha.texto)):
            ext.registrar("fonte_cnpj", campo(digitos(m.group(0)), linha))
        if atual == "1" and (m := _NOME_EMPRESARIAL.search(linha.texto)):
            nome, origem = m.group(1).strip(), linha
            if not nome and i + 1 < len(ls) and not _fronteira(ls[i + 1]):
                i += 1
                nome, origem = ls[i].texto, ls[i]
            if nome:
                ext.registrar("fonte_nome", campo(nome, origem))
        if atual == "2" and (m := TOKEN_CPF.search(linha.texto)):
            ext.registrar("beneficiario", campo(m.group(1), linha))
        if atual in ("3", "4", "5") and (m := _ITEM.match(linha.texto)):
            nome_campo = CAMPOS.get((atual, m.group(1)))
            if nome_campo is None:
                continue
            achado = valor_da_linha(ls, i, _fronteira)
            if achado is None:
                ext.revisar(f"{nome_campo}: valor não encontrado na linha")
            else:
                ext.registrar(nome_campo, campo(achado[0], achado[1]))
                i = ls.index(achado[1], i)


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Coerência, em código (o schema já conferiu tipos, formatos e obrigatórios)."""
    ano = ext.valor("ano_calendario")
    if isinstance(ano, int) and ano_esperado is not None and ano != ano_esperado:
        ext.revisar("ano-calendário do documento diferente do informado na ingestão")
    valores = {n: ext.valor(n) for n in NUMERICOS}
    pares = (("imposto_retido", "rendimentos_tributaveis"),
             ("irrf_decimo_terceiro", "decimo_terceiro"))  # fmt: skip
    for parcela, base in pares:
        p, b = valores.get(parcela), valores.get(base)
        if isinstance(p, Decimal) and isinstance(b, Decimal) and p > b:
            ext.revisar(f"{parcela} maior que {base}")
