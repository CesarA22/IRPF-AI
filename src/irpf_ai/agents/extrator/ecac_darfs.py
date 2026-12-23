"""Relação de DARFs pagos do e-CAC (documentos de arrecadação no período, #132).

Uma linha por DARF: ``NN  número do documento  código  período de apuração  arrecadação
valor total``, e a linha ``Total``. A relação mostra o VALOR TOTAL pago, sem separar principal
e encargos. É o "esperado" da V03: cada linha vira um ``FatoFiscal`` com ``fonte_dado =
'ecac'`` (ADR 0009/#132). O ano-calendário é o do período de arrecadação do cabeçalho.

Na dúvida, revisão: linha repetida (pelo número; DARFs iguais com números diferentes são
duplicidade, que a V03 trata), data impossível, arrecadação fora do período, período de
apuração posterior à arrecadação, total ausente ou que não fecha. Campos por linha com chave
prefixada (``codigo_receita:01``); motivos com o rótulo fixo "linhas".
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator.leitura import (
    DATA,
    PARECE_VALOR,
    TOKEN_CPF,
    Linha,
    ValorAmbiguoError,
    ValorIlegivelError,
    campo,
    chave,
    data_br,
    digitos,
    valores_no_fim,
)
from irpf_ai.agents.extrator.modelos import Ano, Extracao, PseudonimoOuCnpj

TIPO = "TD-RELACAO-DARFS"
TITULO = re.compile(r"RELACAO DE PAGAMENTOS|RELACAO DE DOCUMENTOS DE ARRECADACAO")

_PERIODO = re.compile(rf"PERIODO DE ARRECADACAO:?\s*({DATA})\s*A\s*({DATA})")
_LINHA = re.compile(rf"^(\d{{2}})\s+(\d[\d.\-]{{8,}}\d)\s+(\d{{4}})\s+({DATA})\s+({DATA})\s+(.+)$")
_DINAMICO = re.compile(
    r"^(?:numero_documento|codigo_receita|periodo_apuracao|data_arrecadacao|valor_total):\d{2}$"
)
# Candidata a linha da tabela, mesmo truncada: o índice sozinho ("01") também conta,
# porque a leitura tira os espaços do fim da linha.
_NUMERADA = re.compile(r"^\d{2}(?:\s|$)")
CAMPOS_LINHA = ("numero_documento", "codigo_receita", "periodo_apuracao", "data_arrecadacao",
                "valor_total")  # fmt: skip
LINHAS = "linhas"

IDENTIFICACAO = ("ano_calendario", "contribuinte")
IDENTIFICACAO_LINHA = ("numero_documento", "codigo_receita", "periodo_apuracao",
                       "data_arrecadacao")  # fmt: skip
NUMERICOS_LINHA = ("valor_total", "total")


class Esquema(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    ano_calendario: Ano
    contribuinte: PseudonimoOuCnpj
    arrecadacao_inicio: date
    arrecadacao_fim: date


def publico(nome: str) -> str | None:
    return LINHAS if _DINAMICO.match(nome) or nome == "total:valor_total" else None


def _data(ext: Extracao, nome: str, texto: str, linha: Linha) -> bool:
    d = data_br(texto)
    if d is None:
        ext.revisar(f"{LINHAS}: data ilegível")
        return False
    ext.registrar(nome, campo(d, linha), LINHAS)
    return True


def extrair(ls: list[Linha], ext: Extracao) -> None:
    vistos: set[str] = set()
    numeros: set[str] = set()
    for linha in ls:
        if m := _PERIODO.search(linha.chave):
            inicio, fim = data_br(m.group(1)), data_br(m.group(2))
            if inicio is None or fim is None:
                ext.revisar("período de arrecadação ilegível")
                continue
            if inicio.year != fim.year:  # o contrato admite um ano por documento
                ext.revisar("período de arrecadação fora de um ano-calendário")
            ext.registrar("arrecadacao_inicio", campo(inicio, linha))
            ext.registrar("arrecadacao_fim", campo(fim, linha))
            ext.registrar("ano_calendario", campo(inicio.year, linha))
            continue
        if "CONTRIBUINTE" in linha.chave and (m := TOKEN_CPF.search(linha.texto)):
            ext.registrar("contribuinte", campo(m.group(1), linha))
            continue
        total = chave(linha.texto).startswith("TOTAL")
        m = _LINHA.match(linha.texto)
        if m is None and not total:
            if _NUMERADA.match(linha.texto):  # linha da tabela truncada: nunca some do esperado
                ext.revisar(f"{LINHAS}: linha fora do formato")
            elif PARECE_VALOR.search(linha.texto) and not TOKEN_CPF.search(linha.texto):
                ext.revisar(f"{LINHAS}: linha com valor fora do formato")
            continue
        trecho = m.group(6) if m else linha.texto[len("Total") :]
        try:
            lido = valores_no_fim(trecho, 1)
        except ValorAmbiguoError:
            ext.revisar("valor com separador de milhar ambíguo")
            continue
        except ValorIlegivelError:
            ext.revisar(f"{LINHAS}: valor ilegível")
            continue
        if lido is None or lido[0]:
            ext.revisar(f"{LINHAS}: linha sem o valor total")
            continue
        (valor,) = lido[1]
        if total:
            ext.registrar("total:valor_total", campo(valor, linha), LINHAS)
            continue
        if m is None:  # só o total chega aqui sem a linha
            continue
        numero, documento = m.group(1), digitos(m.group(2))
        if numero in vistos:
            ext.revisar(f"{LINHAS}: linha repetida")
            continue
        if documento in numeros:  # o mesmo comprovante em duas linhas não é outro DARF
            ext.revisar(f"{LINHAS}: número de documento repetido")
            continue
        vistos.add(numero)
        numeros.add(documento)
        ext.registrar(f"numero_documento:{numero}", campo(documento, linha), LINHAS)
        ext.registrar(f"codigo_receita:{numero}", campo(m.group(3), linha), LINHAS)
        _data(ext, f"periodo_apuracao:{numero}", m.group(4), linha)
        _data(ext, f"data_arrecadacao:{numero}", m.group(5), linha)
        ext.registrar(f"valor_total:{numero}", campo(valor, linha), LINHAS)


def linhas_de(ext: Extracao) -> list[str]:
    """Todas as linhas com algum campo (também as da proposta do fallback)."""
    return sorted({n.split(":")[1] for n in ext.campos if _DINAMICO.match(n)})


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    for nome in sorted(set(ext.campos) - set(Esquema.model_fields)):
        if not (_DINAMICO.match(nome) or nome == "total:valor_total"):
            ext.campos.pop(nome)
            ext.revisar("campo extra fora do schema do tipo")
    linhas = linhas_de(ext)
    if not linhas:
        ext.revisar("nenhum DARF encontrado na relação")
    inicio, fim = ext.valor("arrecadacao_inicio"), ext.valor("arrecadacao_fim")
    if isinstance(inicio, date) and isinstance(fim, date) and inicio.year != fim.year:
        ext.revisar("período de arrecadação fora de um ano-calendário")
    numeros: list[object] = []
    for n in linhas:
        if any(f"{c}:{n}" not in ext.campos for c in CAMPOS_LINHA):
            ext.revisar(f"{LINHAS}: linha incompleta")
            continue
        documento = ext.valor(f"numero_documento:{n}")
        if not (isinstance(documento, str) and re.fullmatch(r"\d{10,}", documento)):
            ext.revisar(f"{LINHAS}: número de documento inválido")
        numeros.append(documento)
        valor = ext.valor(f"valor_total:{n}")
        periodo, pago = ext.valor(f"periodo_apuracao:{n}"), ext.valor(f"data_arrecadacao:{n}")
        codigo = ext.valor(f"codigo_receita:{n}")
        if not (isinstance(valor, Decimal) and valor > 0):
            ext.revisar(f"{LINHAS}: valor total ausente ou não positivo")
        if not (isinstance(codigo, str) and re.fullmatch(r"\d{4}", codigo)):
            ext.revisar(f"{LINHAS}: código da receita inválido")
        if not (isinstance(periodo, date) and isinstance(pago, date)):
            ext.revisar(f"{LINHAS}: data inválida")  # também na proposta do fallback
            continue
        if periodo > pago:
            ext.revisar(f"{LINHAS}: período de apuração posterior à arrecadação")
        if isinstance(inicio, date) and isinstance(fim, date) and not inicio <= pago <= fim:
            ext.revisar(f"{LINHAS}: arrecadação fora do período da relação")
    if len(numeros) != len(set(map(str, numeros))):  # também na proposta do fallback
        ext.revisar(f"{LINHAS}: número de documento repetido")
    total = ext.valor("total:valor_total")
    parcelas = [ext.valor(f"valor_total:{n}") for n in linhas]
    if not isinstance(total, Decimal):
        ext.revisar(f"{LINHAS}: total impresso ausente")
    elif (
        all(isinstance(p, Decimal) for p in parcelas)
        and sum((p for p in parcelas if isinstance(p, Decimal)), Decimal(0)) != total
    ):
        ext.revisar(f"{LINHAS}: soma das linhas difere do total impresso")
    ano = ext.valor("ano_calendario")
    if isinstance(ano, int) and ano_esperado is not None and ano != ano_esperado:
        ext.revisar("ano-calendário do documento diferente do informado na ingestão")
