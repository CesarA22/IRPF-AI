"""Seções do documento: o SUBSIDIA do tipo, refinado pela evidência dos campos extraídos.

O refino só RETIRA seções do SUBSIDIA, nunca acrescenta. Ele vale só quando a extração saiu
``ok``. Cada seção com regra de campo fica se a regra acha evidência e sai se não acha. Uma
seção sem regra para o tipo fica pelo SUBSIDIA. Se nenhuma seção sobra, volta o SUBSIDIA
inteiro: na dúvida, o consultor vê todas.

As regras são hipóteses v0, a validar com o ponto focal sobre a amostra real. Comparações
são feitas em código (regra 1 do produto).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal

from irpf_ai.agents.classificador.modelos import Valor

Campos = Mapping[str, Valor]
Regra = Callable[[Campos], str | None]

# Códigos de DARF das verificações do seed (data/seed/ontologia/verificacoes.yaml, só com fonte
# pública, #8). Ganho de capital (4600) e renda variável (6015) vão para a seção 13, como os
# códigos da V05. Carnê-leão (0190) e imposto complementar (0246) vão para a 8, o restante da
# V03. Código fora das duas listas não é evidência de seção: 0211 (quota do exercício
# anterior) não alimenta seção do ano, e 8523 aguarda fonte pública no seed.
CODIGOS_GCAP_RV = frozenset({"4600", "6015"})
CODIGOS_IMPOSTO_PAGO = frozenset({"0190", "0246"})


def _positivo(campos: Campos, nome: str) -> bool:
    v = campos.get(nome)
    return isinstance(v, Decimal | int) and not isinstance(v, bool) and v > 0


def _algum_positivo(*nomes: str) -> Regra:
    def regra(campos: Campos) -> str | None:
        for nome in nomes:
            if _positivo(campos, nome):
                return f"campo {nome} maior que zero"
        return None

    return regra


def _saldo_positivo(campos: Campos) -> str | None:
    for nome in campos:
        if nome.startswith(("saldo:", "saldo_total:")) and _positivo(campos, nome):
            return "saldo informado maior que zero"
    return None


def _codigo(campos: Campos) -> str | None:
    v = campos.get("codigo_receita")
    return v if isinstance(v, str) else None


def _darf_gcap_rv(campos: Campos) -> str | None:
    codigo = _codigo(campos)
    return (
        "código de receita de ganho de capital ou renda variável"
        if codigo in CODIGOS_GCAP_RV
        else None
    )


def _darf_imposto_pago(campos: Campos) -> str | None:
    if _codigo(campos) in CODIGOS_IMPOSTO_PAGO:
        return "código de receita de carnê-leão ou imposto complementar"
    return None


def _darf_dezembro_pago_em_janeiro(campos: Campos) -> str | None:
    """Período de dezembro pago em JANEIRO do ano seguinte (convenção do projeto no ADR 0008, a
    mesma do gabarito dos documentos sintéticos). Fevereiro em diante não conta."""
    periodo, pago = campos.get("periodo_apuracao"), campos.get("data_arrecadacao")
    if (
        isinstance(periodo, date)
        and isinstance(pago, date)
        and periodo.month == 12
        and (pago.year, pago.month) == (periodo.year + 1, 1)
    ):
        return "período de dezembro pago em janeiro do ano seguinte"
    return None


REGRAS: dict[str, dict[int, Regra]] = {
    "TD-INFORME-RENDIMENTOS-PJ": {
        3: _algum_positivo("rendimentos_tributaveis"),
        5: _algum_positivo("lucros_dividendos"),
        6: _algum_positivo("decimo_terceiro"),
        8: _algum_positivo("imposto_retido", "irrf_decimo_terceiro"),
    },
    "TD-INFORME-FINANCEIRO": {
        5: _algum_positivo("rendimentos_isentos"),
        6: _algum_positivo("rendimentos_exclusivos"),
        8: _algum_positivo("irrf"),
        11: _saldo_positivo,
    },
    "TD-DARF": {
        8: _darf_imposto_pago,
        12: _darf_dezembro_pago_em_janeiro,
        13: _darf_gcap_rv,
    },
}


def refinar(
    tipo: str, subsidia: tuple[int, ...], campos: Campos
) -> tuple[tuple[int, ...], list[str]]:
    """Seções que ficam e as frases que justificam cada decisão (sem valor do documento)."""
    regras = REGRAS.get(tipo)
    if not regras or not campos:
        return subsidia, []
    ficam: list[int] = []
    frases: list[str] = []
    for secao in subsidia:
        regra = regras.get(secao)
        if regra is None:
            ficam.append(secao)
            continue
        motivo = regra(campos)
        if motivo is None:
            frases.append(f"Seção {secao} retirada: sem evidência nos campos extraídos.")
        else:
            ficam.append(secao)
            frases.append(f"Seção {secao}: {motivo}.")
    if not ficam:
        return subsidia, ["Nenhuma seção com evidência nos campos: ficam todas as do SUBSIDIA."]
    return tuple(ficam), frases


# ------------------------------------------------- evidência no TEXTO (sem extração)

# Código de receita com rótulo antes ("CÓDIGO DA RECEITA 6015", "COD 4600", "RECEITA 0190") ou
# com a descrição depois ("0190 IRPF CARNÊ-LEÃO"), no texto normalizado. Número solto não conta.
_CODIGO_NO_TEXTO = re.compile(
    r"\b(?:COD(?:IGO)?(?: DA RECEITA)?|RECEITA)\s+(\d{4})\b|\b(\d{4})\s+(?:IRPF|CARNE LEAO)\b"
)
# Período de apuração de dezembro ("PA 12 2025", "PERIODO DE APURACAO 31 12 2025") e as datas
# de LIQUIDAÇÃO: a arrecadação explícita ("DATA DE ARRECADACAO 29 01 2026", "ARRECADADO EM
# ...") e, sem ela, o pagamento ("PAGO EM ...", "DATA DO PAGAMENTO ...", "PAGAMENTO EFETUADO
# EM ..."). O rótulo inteiro conta: com prazo, limite, vencimento, previsão ou agendamento nas
# palavras do rótulo antes da data ("AGENDAMENTO DE PAGAMENTO", "DATA LIMITE DO PAGAMENTO") ou
# logo depois dela ("30 01 2026 AGENDADO"), a data não é liquidação. O vencimento do
# carnê-leão de dezembro cai em janeiro mesmo quando o pagamento atrasa.
_PA_DEZEMBRO = re.compile(r"\b(?:PA|PERIODO DE APURACAO)\s+(?:\d{2}\s+)?12\s+(\d{4})\b")
_LIQUIDACAO = re.compile(
    r"\b(ARRECADACAO|ARRECADADO|PAGAMENTO|PAGO)(?:\s+(?:EFETUADO|REALIZADO))?(?:\s+EM)?"
    r"\s+\d{2}\s+(\d{2})\s+(\d{4})\b"
)
# Depois da data, só o adjetivo da própria data a desqualifica ("30 01 2026 AGENDADO",
# "30 01 2026 AGENDADO 1 512 64"), venha o que vier depois dele: sem arrecadação explícita,
# agendamento não prova liquidação. Um substantivo depois da data é o rótulo do campo
# seguinte ("29 01 2026 VENCIMENTO 30 01 2026") e não a desqualifica.
_ADJETIVO_DA_DATA = re.compile(r"^(?:AGENDAD\w*|PREVIST\w*|PROGRAMAD\w*)$")
# Documento que fala em agendamento, programação ou previsão (comprovante de agendamento):
# aí só a arrecadação explícita prova a liquidação, nunca a data de "pagamento".
_AGENDAMENTO = re.compile(r"\b(?:AGEND\w*|PROGRAMAD\w*|PROGRAMACAO|PREVIS\w*|PREVIST\w*)\b")
_NAO_LIQUIDA = re.compile(
    r"^(?:AGEND\w*|PRAZO|LIMITE|VENCIMENTO|VENCE\w*|PREVIS\w*|PREVIST\w*|PROGRAMAD\w*|"
    r"MAXIM\w*|ATE|PARA|SER|FUTUR\w*)$"
)


# Preposição que deixa um rótulo em aberto no fim da linha ("PRAZO PARA" / "PAGAMENTO ...").
_PREPOSICAO = frozenset({"PARA", "DE", "DO", "DA", "DOS", "DAS", "AO", "EM"})


def _rotulo_antes(texto: str, inicio: int) -> list[str]:
    """As palavras do rótulo antes de ``inicio``: até quatro, na mesma linha, parando no
    número anterior (a data ou o valor do campo de antes). O rótulo quebrado continua na linha
    de cima (a última não vazia) quando ela termina em preposição ("PRAZO PARA" / "PAGAMENTO
    ...") ou quando, nesta linha, antes do termo só há preposição ("DATA LIMITE" / "DE
    PAGAMENTO ..."); e só conta se a cauda de cima tem qualificador negativo. Campo completo na
    linha de cima ("30 01 2026 AGENDADO" / "DATA DE ARRECADACAO ...") não entra."""
    linhas = texto[:inicio].split("\n")
    palavras: list[str] = []
    for palavra in reversed(linhas[-1].split()):
        if palavra.isdigit() or len(palavras) == 4:
            return palavras
        palavras.append(palavra)
    anterior = next((linha.split() for linha in reversed(linhas[:-1]) if linha.split()), [])
    so_preposicao = bool(palavras) and all(p in _PREPOSICAO for p in palavras)
    if not anterior or not (anterior[-1] in _PREPOSICAO or so_preposicao):
        return palavras
    cauda: list[str] = []
    for palavra in reversed(anterior):
        if palavra.isdigit() or len(cauda) == 4:
            break
        cauda.append(palavra)
    if any(_NAO_LIQUIDA.match(p) for p in cauda):
        palavras.extend(cauda)
    return palavras


def _qualifica_a_data(seguintes: list[str]) -> bool:
    """As até duas palavras depois da data a qualificam como agendada, prevista ou programada
    (antes de qualquer número)."""
    for palavra in seguintes[:2]:
        if palavra.isdigit():
            return False
        if _ADJETIVO_DA_DATA.match(palavra):
            return True
    return False


def _liquidacoes(texto: str) -> list[tuple[int, int]]:
    """(mês, ano) das datas de liquidação: as de arrecadação, se houver, senão as de
    pagamento. Data com rótulo de prazo, limite, vencimento ou agendamento não entra."""
    arrecadacao: list[tuple[int, int]] = []
    pagamento: list[tuple[int, int]] = []
    for m in _LIQUIDACAO.finditer(texto):
        if any(_NAO_LIQUIDA.match(p) for p in _rotulo_antes(texto, m.start())):
            continue
        if _qualifica_a_data(texto[m.end() :].split("\n", 1)[0].split()):
            continue
        destino = arrecadacao if m.group(1).startswith("ARRECAD") else pagamento
        destino.append((int(m.group(2)), int(m.group(3))))
    if arrecadacao:
        return arrecadacao
    return [] if _AGENDAMENTO.search(texto) else pagamento


TIPOS_POR_TEXTO = ("TD-DARF", "TD-RELACAO-DARFS")


def refinar_por_texto(
    tipo: str, subsidia: tuple[int, ...], texto_normalizado: str
) -> tuple[tuple[int, ...], list[str]]:
    """Seções do DARF ou da relação de DARFs pelos códigos de receita escritos no texto,
    quando não há campos extraídos. Mesma semântica de ``refinar``: só retira seções."""
    if tipo not in TIPOS_POR_TEXTO:
        return subsidia, []
    # código e período numa cópia em texto plano (as palavras deles podem quebrar de linha);
    # a liquidação, no texto por linha, para o rótulo de um campo não alcançar o de cima
    plano = " ".join(texto_normalizado.split())
    codigos = {a or b for a, b in _CODIGO_NO_TEXTO.findall(plano)}
    if not codigos:
        return subsidia, []
    anos_pa = {int(a) for a in _PA_DEZEMBRO.findall(plano)}
    datas = set(_liquidacoes(texto_normalizado))
    # todas as liquidações em janeiro do ano seguinte a um dezembro; na dúvida, sem a 12
    dezembro_em_janeiro = bool(anos_pa and datas) and all(
        mes == 1 and ano - 1 in anos_pa for mes, ano in datas
    )
    evidencia = {
        8: "código de receita de carnê-leão ou imposto complementar no texto"
        if codigos & CODIGOS_IMPOSTO_PAGO
        else None,
        13: "código de receita de ganho de capital ou renda variável no texto"
        if codigos & CODIGOS_GCAP_RV
        else None,
        12: "período de dezembro pago em janeiro do ano seguinte, no texto"
        if dezembro_em_janeiro
        else None,
    }
    ficam: list[int] = []
    frases: list[str] = []
    for secao in subsidia:
        motivo = evidencia.get(secao, "")
        if motivo == "":  # sem regra de texto para a seção: fica
            ficam.append(secao)
        elif motivo is None:
            frases.append(f"Seção {secao} retirada: sem evidência no texto.")
        else:
            ficam.append(secao)
            frases.append(f"Seção {secao}: {motivo}.")
    if not ficam:
        return subsidia, ["Nenhuma seção com evidência no texto: ficam todas as do SUBSIDIA."]
    return tuple(ficam), frases
