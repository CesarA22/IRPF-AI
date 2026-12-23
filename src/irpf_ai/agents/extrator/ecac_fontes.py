"""Relatório de fontes pagadoras do e-CAC (rendimentos informados por fontes pagadoras, #132).

Uma linha por fonte: ``NN  CNPJ  rendimento tributável  IRRF  13º salário  IRRF sobre o 13º``,
e a linha ``Total`` das quatro colunas. É o "esperado" do Verificador (V01, V08): cada linha
vira um ``FatoFiscal`` com ``fonte_dado = 'ecac'`` (ADR 0009/#132).

Na dúvida, revisão: linha repetida, linha sem as quatro colunas, CNPJ com DV inválido, total
ausente ou que não fecha (conferido em ``validar``, que também roda na proposta do fallback),
IRRF maior que o rendimento. Os campos são por linha, com chave prefixada
(``rendimento:01``), e os motivos usam o rótulo fixo "linhas".
"""

from __future__ import annotations

import re
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    PARECE_VALOR,
    TOKEN_CPF,
    Linha,
    ValorAmbiguoError,
    ValorIlegivelError,
    campo,
    chave,
    digitos,
    valores_no_fim,
)
from irpf_ai.agents.extrator.modelos import Ano, Extracao, Pseudonimo
from irpf_ai.core.security import cnpj_valido

TIPO = "TD-RELATORIO-FONTES-PAGADORAS"
TITULO = re.compile(r"RENDIMENTOS INFORMADOS POR FONTES PAGADORAS")

_ANO = re.compile(r"ANO[- ]CALENDARIO:?\s*(\d{4})")
_LINHA = re.compile(rf"^(\d{{2}})\s+({CNPJ})\s+(.+)$")
COLUNAS = ("rendimento", "irrf", "decimo_terceiro", "irrf_decimo_terceiro")
_DINAMICO = re.compile(
    r"^(?:fonte_cnpj|rendimento|irrf|decimo_terceiro|irrf_decimo_terceiro):\d{2}$"
)
_TOTAL = re.compile(r"^total:(?:rendimento|irrf|decimo_terceiro|irrf_decimo_terceiro)$")
# Candidata a linha da tabela, mesmo truncada: o índice sozinho ("01") também conta,
# porque a leitura tira os espaços do fim da linha.
_NUMERADA = re.compile(r"^\d{2}(?:\s|$)")
LINHAS = "linhas"  # rótulo fixo dos campos por linha nos motivos

IDENTIFICACAO = ("ano_calendario", "beneficiario")
IDENTIFICACAO_LINHA = ("fonte_cnpj",)
NUMERICOS_LINHA = (*COLUNAS, "total")


class Esquema(BaseModel):
    """Fixos no schema estrito; as linhas (``<coluna>:NN``) e os totais são conferidos em
    ``validar`` (o nome depende da linha)."""

    model_config = ConfigDict(strict=True, extra="allow")

    ano_calendario: Ano
    beneficiario: Pseudonimo


def publico(nome: str) -> str | None:
    return LINHAS if _DINAMICO.match(nome) or _TOTAL.match(nome) else None


def extrair(ls: list[Linha], ext: Extracao) -> None:
    vistas: set[str] = set()
    for linha in ls:
        if m := _ANO.search(linha.chave):
            ext.registrar("ano_calendario", campo(int(m.group(1)), linha))
            continue
        if "BENEFICIARIO" in linha.chave and (m := TOKEN_CPF.search(linha.texto)):
            ext.registrar("beneficiario", campo(m.group(1), linha))
            continue
        m = _LINHA.match(linha.texto)
        total = chave(linha.texto).startswith("TOTAL")
        if m is None and not total:
            if _NUMERADA.match(linha.texto):  # linha da tabela truncada: nunca some do esperado
                ext.revisar(f"{LINHAS}: linha fora do formato")
            elif PARECE_VALOR.search(linha.texto) and not TOKEN_CPF.search(linha.texto):
                ext.revisar(f"{LINHAS}: linha com valor fora do formato")
            continue
        trecho = m.group(3) if m else linha.texto[len("Total") :]
        try:
            lido = valores_no_fim(trecho, len(COLUNAS))
        except ValorAmbiguoError:
            ext.revisar("valor com separador de milhar ambíguo")
            continue
        except ValorIlegivelError:
            ext.revisar(f"{LINHAS}: valor ilegível")
            continue
        if lido is None or lido[0]:  # sobrou texto entre o CNPJ e os valores
            ext.revisar(f"{LINHAS}: linha sem as quatro colunas")
            continue
        _, valores = lido
        if total:
            for coluna, valor in zip(COLUNAS, valores, strict=True):
                ext.registrar(f"total:{coluna}", campo(valor, linha), LINHAS)
            continue
        if m is None:  # só o total chega aqui sem a linha
            continue
        numero = m.group(1)
        if numero in vistas:
            ext.revisar(f"{LINHAS}: linha repetida")
            continue
        vistas.add(numero)
        ext.registrar(f"fonte_cnpj:{numero}", campo(digitos(m.group(2)), linha), LINHAS)
        for coluna, valor in zip(COLUNAS, valores, strict=True):
            ext.registrar(f"{coluna}:{numero}", campo(valor, linha), LINHAS)


def linhas_de(ext: Extracao) -> list[str]:
    """Todas as linhas com algum campo (também as da proposta do fallback)."""
    return sorted({n.split(":")[1] for n in ext.campos if _DINAMICO.match(n)})


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    for nome in sorted(set(ext.campos) - set(Esquema.model_fields)):
        if not (_DINAMICO.match(nome) or _TOTAL.match(nome)):
            ext.campos.pop(nome)
            ext.revisar("campo extra fora do schema do tipo")
    linhas = linhas_de(ext)
    if not linhas:
        ext.revisar("nenhuma fonte pagadora encontrada")
    for numero in linhas:
        if any(f"{c}:{numero}" not in ext.campos for c in ("fonte_cnpj", *COLUNAS)):
            ext.revisar(f"{LINHAS}: linha incompleta")
            continue
        cnpj = ext.valor(f"fonte_cnpj:{numero}")
        if not (isinstance(cnpj, str) and re.fullmatch(r"\d{14}", cnpj) and cnpj_valido(cnpj)):
            ext.campos.pop(f"fonte_cnpj:{numero}", None)
            ext.revisar(f"{LINHAS}: CNPJ inválido")
        valores = [ext.valor(f"{c}:{numero}") for c in COLUNAS]
        if not all(isinstance(v, Decimal) and v >= 0 for v in valores):
            ext.revisar(f"{LINHAS}: valor ausente ou negativo")
            continue
        rendimento, irrf, decimo, irrf13 = valores
        if irrf > rendimento or irrf13 > decimo:  # type: ignore[operator]
            ext.revisar(f"{LINHAS}: IRRF maior que o rendimento")
    for coluna in COLUNAS:
        total = ext.valor(f"total:{coluna}")
        parcelas = [ext.valor(f"{coluna}:{n}") for n in linhas]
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
