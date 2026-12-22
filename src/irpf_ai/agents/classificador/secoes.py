"""Seções do documento: o SUBSIDIA do tipo, refinado pela evidência dos campos extraídos.

O refino só RETIRA seções do SUBSIDIA, nunca acrescenta. Ele vale só quando a extração saiu
``ok``. Cada seção com regra de campo fica se a regra acha evidência e sai se não acha. Uma
seção sem regra para o tipo fica pelo SUBSIDIA. Se nenhuma seção sobra, volta o SUBSIDIA
inteiro: na dúvida, o consultor vê todas.

As regras são hipóteses v0, a validar com o ponto focal sobre a amostra real. Comparações
são feitas em código (regra 1 do produto).
"""

from __future__ import annotations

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


def _darf_dezembro_pago_depois(campos: Campos) -> str | None:
    periodo, pago = campos.get("periodo_apuracao"), campos.get("data_arrecadacao")
    if (
        isinstance(periodo, date)
        and isinstance(pago, date)
        and periodo.month == 12
        and pago.year == periodo.year + 1
    ):
        return "período de dezembro pago no ano seguinte"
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
        12: _darf_dezembro_pago_depois,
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
