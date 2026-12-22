"""Recibo de despesa dedutível (saúde ou instrução): texto livre, lido pela frase.

"Recebi(emos) de <pagador>, CPF <token>, a importância de R$ X, referente a <serviço> ...
paciente/aluno <beneficiário>, CPF <token> ... data ... <prestador> (CNPJ, ou CRM/CRO e CPF)".
O beneficiário ausente é o próprio pagador. O prestador é o CNPJ do recibo, se houver; senão,
o CPF (token) que não é o do pagador nem o do beneficiário. CPF em claro já foi barrado
antes, no documento inteiro (``extrator``).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    DATA,
    DINHEIRO,
    TOKEN_CPF,
    Linha,
    TextoCorrido,
    ambiguo,
    campo,
    data_br,
    digitos,
    dinheiro,
)
from irpf_ai.agents.extrator.modelos import Dinheiro, Extracao, Pseudonimo, PseudonimoOuCnpj

TIPO = "TD-RECIBO-DESPESA-DEDUTIVEL"
TITULO = re.compile(r"\bRECIBO\b")

_I = re.IGNORECASE
_PAGADOR = re.compile(r"RECEB(?:I|EMOS)\s+D[EOA]\b(.{0,160}?)<cpf:([0-9a-f]{64})>", _I | re.S)
_VALOR = re.compile(
    rf"(?:IMPORT[AÂ]NCIA|QUANTIA|VALOR)\s+DE\s+(-)?\s*R\$\s*({DINHEIRO})|(-)?\s*R\$\s*({DINHEIRO})",
    _I,
)
_BENEFICIARIO = re.compile(
    r"(?:PACIENTE|ALUN[OA]|BENEFICI[AÁ]RI[OA])\b.{0,120}?<cpf:([0-9a-f]{64})>", _I | re.S
)
_DATA_PAGAMENTO = re.compile(rf"DATA(?:\s+DO\s+PAGAMENTO)?:\s*({DATA})", _I)
_DATA_LOCAL = re.compile(rf"[A-ZÀ-Úa-zà-ú ]+,\s*({DATA})")
_SAUDE = re.compile(
    r"M[EÉ]DIC|CONSULTA|ODONTO|DENT[AI]|PSIC[OÓ]LOG|FISIOTERAP|FONOAUDI|HOSPITAL|EXAME|"
    r"TERAPIA OCUPACIONAL",
    _I,
)
_INSTRUCAO = re.compile(
    r"ESCOLA|MENSALIDADE|INSTRU[CÇ][AÃ]O|ENSINO|FACULDADE|UNIVERSIDADE|CRECHE", _I
)

NUMERICOS = ("valor",)
IDENTIFICACAO = ("pagador", "beneficiario", "prestador", "data", "natureza")


class Esquema(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    pagador: Pseudonimo
    beneficiario: Pseudonimo | None = None
    prestador: PseudonimoOuCnpj
    valor: Dinheiro
    data: date
    natureza: Literal["saude", "instrucao"]


def extrair(ls: list[Linha], ext: Extracao) -> None:
    corrido = TextoCorrido.de(ls)
    t = corrido.texto
    if m := _PAGADOR.search(t):
        ext.registrar("pagador", campo(m.group(2), corrido.linha_em(m.start(2))))
    if m := _VALOR.search(t):
        sinal, numero = (1, 2) if m.group(2) else (3, 4)
        if ambiguo(t, m.start(numero), m.group(numero)):
            ext.revisar("valor com separador de milhar ambíguo")
        else:
            valor = dinheiro(m.group(numero), negativo=m.group(sinal) is not None)
            ext.registrar("valor", campo(valor, corrido.linha_em(m.start(numero))))
    if m := _BENEFICIARIO.search(t):
        ext.registrar("beneficiario", campo(m.group(1), corrido.linha_em(m.start(1))))
    elif "pagador" in ext.campos:
        ext.campos["beneficiario"] = ext.campos["pagador"]  # o próprio pagador
    if m := re.search(CNPJ, t):
        ext.registrar("prestador", campo(digitos(m.group(0)), corrido.linha_em(m.start())))
    else:
        usados = {ext.valor("pagador"), ext.valor("beneficiario")}
        for m in TOKEN_CPF.finditer(t):
            if m.group(1) not in usados:
                ext.registrar("prestador", campo(m.group(1), corrido.linha_em(m.start(1))))
                break
    if m := _DATA_PAGAMENTO.search(t) or _DATA_LOCAL.search(t):
        data = data_br(m.group(1))
        if data is None:
            ext.revisar("data: data ilegível")
        else:
            ext.registrar("data", campo(data, corrido.linha_em(m.start(1))))
    # Natureza pelo que vem depois de "referente" (o nome da clínica não decide sozinho).
    ref = re.search(r"REFERENTE", t, _I)
    deslocamento = ref.end() if ref else 0
    trecho = t[deslocamento:]
    saude, instrucao = _SAUDE.search(trecho), _INSTRUCAO.search(trecho)
    if saude is not None and instrucao is None:
        ext.registrar("natureza", campo("saude", corrido.linha_em(deslocamento + saude.start())))
    elif instrucao is not None and saude is None:
        posicao = deslocamento + instrucao.start()
        ext.registrar("natureza", campo("instrucao", corrido.linha_em(posicao)))


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Coerência, em código (o schema já conferiu tipos, formatos e obrigatórios)."""
    valor = ext.valor("valor")
    if isinstance(valor, Decimal) and valor == 0:
        ext.revisar("valor do recibo não positivo")
    prestador = ext.valor("prestador")
    if prestador is not None and prestador == ext.valor("pagador"):
        ext.revisar("prestador igual ao pagador")
    data = ext.valor("data")
    if isinstance(data, date) and ano_esperado is not None and data.year != ano_esperado:
        ext.revisar("data do recibo fora do ano-calendário")
