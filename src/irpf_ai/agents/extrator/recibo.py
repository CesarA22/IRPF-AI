"""Recibo de despesa dedutível (saúde ou instrução): texto livre, lido pela frase.

"Recebi(emos) de <pagador>, CPF <token>, a importância de R$ X, referente a <serviço> ...
paciente/aluno <beneficiário>, CPF <token> ... data ... <prestador> (CNPJ, ou CRM/CRO e CPF)".

Cada papel é lido só na sua cláusula, que termina no ponto final, no ponto e vírgula ou no
começo de outro elemento do recibo (valor, serviço, data, outro papel, CRM, CNPJ):
- pagador: o único CPF da cláusula de "recebi de". "Recebi do paciente X" faz de X pagador e
  beneficiário;
- beneficiário: o único CPF da cláusula de "paciente", "aluno" ou "beneficiário". Indicado e
  sem CPF, revisão. Sem nenhuma indicação, é o próprio pagador;
- prestador: o CNPJ do recibo ou, sem CNPJ, o único CPF que não é do pagador nem do
  beneficiário;
- natureza: só a cláusula do serviço ("referente a ...", até a vírgula ou o fim da frase),
  nunca o cabeçalho ou a assinatura. Ausente ou ambígua, revisão.
Todas as ocorrências contam (duas vias, valor no título): repetição idêntica passa e
divergência vai para revisão. CPF em claro já foi barrado antes, no documento inteiro.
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
    corrompido,
    data_br,
    digitos,
    dinheiro,
)
from irpf_ai.agents.extrator.modelos import Dinheiro, Extracao, Pseudonimo, PseudonimoOuCnpj

TIPO = "TD-RECIBO-DESPESA-DEDUTIVEL"
TITULO = re.compile(r"\bRECIBO\b")

_I = re.IGNORECASE
_PAPEL = r"PACIENTE|ALUN[OA]|BENEFICI[AÁ]RI[OA]"
_PAGADOR = re.compile(rf"\bRECEB(?:I|EMOS)\s+D[EOA]S?\b(?:\s*\(A\))?(?:\s+(?:{_PAPEL})\b)?", _I)
_BENEFICIARIO = re.compile(rf"\b(?:{_PAPEL})\b", _I)
_FIM = (
    r"\.(?=\s|$)|;|\bREFERENTE|\bRELATIV[OA]|\bIMPORT[AÂ]NCIA\b|\bQUANTIA\b|\bVALOR\b|R\$|"
    r"\bDATA\b|\bCRM\b|\bCRO\b|\bCNPJ\b|\bRECEB"
)
_FIM_PAGADOR = re.compile(rf"{_FIM}|\b(?:{_PAPEL})\b", _I)
_FIM_BENEFICIARIO = re.compile(_FIM, _I)
_ALCANCE = 200
_VALOR = re.compile(
    rf"(?:IMPORT[AÂ]NCIA|QUANTIA|VALOR)\s+DE\s+(-)?\s*R\$\s*({DINHEIRO})|(-)?\s*R\$\s*({DINHEIRO})",
    _I,
)
_DATA_PAGAMENTO = re.compile(rf"DATA(?:\s+DO\s+PAGAMENTO)?:\s*({DATA})", _I)
_DATA_LOCAL = re.compile(rf"[A-ZÀ-Úa-zà-ú ]+,\s*({DATA})")
_SERVICO = re.compile(r"\b(?:REFERENTES?|RELATIV[OA]S?)\b", _I)
_SO_PREPOSICAO = re.compile(r"^\s*(?:[AÀ]S?|AOS?|DE|D[OA]S?)?\s*$", _I)
_FIM_SERVICO = re.compile(r"[.;,]")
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


def _cpfs_da_clausula(t: str, inicio: int, fim: re.Pattern[str]) -> list[re.Match[str]]:
    trecho = t[inicio : inicio + _ALCANCE]
    corte = fim.search(trecho)
    limite = inicio + (corte.start() if corte else len(trecho))
    return list(TOKEN_CPF.finditer(t, inicio, limite))


def _papel(ext: Extracao, corrido: TextoCorrido, nome: str, cpfs: list[re.Match[str]]) -> None:
    if len({m.group(1) for m in cpfs}) > 1:
        ext.revisar(f"{nome}: mais de um CPF na mesma cláusula")
    elif cpfs:
        ext.registrar(nome, campo(cpfs[0].group(1), corrido.linha_em(cpfs[0].start(1))))
    elif nome == "beneficiario":
        ext.revisar("beneficiario: indicado sem CPF")


def _pessoas(ext: Extracao, corrido: TextoCorrido) -> None:
    t = corrido.texto
    for m in _PAGADOR.finditer(t):
        cpfs = _cpfs_da_clausula(t, m.end(), _FIM_PAGADOR)
        if cpfs:
            _papel(ext, corrido, "pagador", cpfs)
    indicacoes = list(_BENEFICIARIO.finditer(t))
    for m in indicacoes:
        _papel(ext, corrido, "beneficiario", _cpfs_da_clausula(t, m.end(), _FIM_BENEFICIARIO))
    if not indicacoes and "pagador" in ext.campos:
        ext.campos["beneficiario"] = ext.campos["pagador"]  # o próprio pagador
    cnpjs = list(re.finditer(CNPJ, t))
    for m in cnpjs:
        ext.registrar("prestador", campo(digitos(m.group(0)), corrido.linha_em(m.start())))
    if not cnpjs:
        usados = {ext.valor("pagador"), ext.valor("beneficiario")}
        sobra = {m.group(1): m for m in TOKEN_CPF.finditer(t) if m.group(1) not in usados}
        if len(sobra) > 1:
            ext.revisar("prestador: mais de um CPF candidato")
        elif sobra:
            m = next(iter(sobra.values()))
            ext.registrar("prestador", campo(m.group(1), corrido.linha_em(m.start(1))))


def _natureza(ext: Extracao, corrido: TextoCorrido) -> None:
    t = corrido.texto
    for m in _SERVICO.finditer(t):
        i = corrido.indice(m.end())
        fim = corrido.fim_da_linha(i)
        if _SO_PREPOSICAO.match(t[m.end() : fim]) and i + 1 < len(corrido.ls):
            fim = corrido.fim_da_linha(i + 1)  # "referente a" no fim da linha: o serviço segue
        clausula = t[m.end() : fim]
        if corte := _FIM_SERVICO.search(clausula):
            clausula = clausula[: corte.start()]
        saude, instrucao = _SAUDE.search(clausula), _INSTRUCAO.search(clausula)
        if saude and instrucao:
            ext.revisar("natureza: ambígua")
        elif achado := saude or instrucao:
            natureza = "saude" if saude else "instrucao"
            ext.registrar("natureza", campo(natureza, corrido.linha_em(m.end() + achado.start())))


def extrair(ls: list[Linha], ext: Extracao) -> None:
    corrido = TextoCorrido.de(ls)
    t = corrido.texto
    _pessoas(ext, corrido)
    if corrompido(t):  # "R$ 7S0,00": o token inteiro é ilegível, e nenhum sufixo vale
        ext.revisar("valor: valor ilegível")
    for m in _VALOR.finditer(t):
        sinal, numero = (1, 2) if m.group(2) else (3, 4)
        if ambiguo(t, m.start(numero), m.group(numero)):
            ext.revisar("valor com separador de milhar ambíguo")
            continue
        valor = dinheiro(m.group(numero), negativo=m.group(sinal) is not None)
        ext.registrar("valor", campo(valor, corrido.linha_em(m.start(numero))))
    for padrao in (_DATA_PAGAMENTO, _DATA_LOCAL):
        for m in padrao.finditer(t):
            data = data_br(m.group(1))
            if data is None:
                ext.revisar("data: data ilegível")
            else:
                ext.registrar("data", campo(data, corrido.linha_em(m.start(1))))
    _natureza(ext, corrido)


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Coerência, em código (o schema já conferiu tipos, formatos e obrigatórios)."""
    valor = ext.valor("valor")
    if isinstance(valor, Decimal) and valor == 0:
        ext.revisar("valor do recibo não positivo")
    prestador = ext.valor("prestador")
    if prestador is not None and prestador == ext.valor("pagador"):
        ext.revisar("prestador igual ao pagador")
    if prestador is not None and prestador == ext.valor("beneficiario"):
        ext.revisar("prestador igual ao beneficiário")
    data = ext.valor("data")
    if isinstance(data, date) and ano_esperado is not None and data.year != ano_esperado:
        ext.revisar("data do recibo fora do ano-calendário")
