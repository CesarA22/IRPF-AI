"""V01 (fontes pagadoras do e-CAC sem informe) e a base comum das regras do e-CAC, sem banco
(#132, ADR 0010)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from irpf_ai.checks.verificador.regras import fontes, grafo1
from irpf_ai.checks.verificador.regras.v01 import SEM_ANO, V01
from irpf_ai.checks.verificador.regras.v01 import avaliar_dados as v01
from tests.unit.checks.fontes_ecac import (
    APROVADO,
    CNPJ_A,
    CNPJ_B,
    DEPENDENTE,
    INFORME,
    RELATORIO,
    TITULAR,
    D,
    Leitor,
    bruto,
    dados,
    informe,
    linha,
    recebido,
)


def _v01(esperados: list[Any], informes: list[Any] | None = None, **kw: Any) -> list[Any]:
    return v01(dados(esperados, informes, **kw), D, APROVADO)


def _situacoes(achados: list[Any]) -> list[tuple[str, str]]:
    return [(a.alvo.rsplit("/", 1)[1], a.situacao) for a in achados]


# --------------------------------------------------------------- pendente e presença


def test_fonte_sem_informe_e_pendente_e_cita_o_relatorio() -> None:
    [a] = _v01([linha(valor=12000.0)])

    assert (a.alvo, a.situacao) == (f"FatoFiscal:{D}/documento/rel/linha-01", "pendente")
    assert a.documentos == (f"Documento:{RELATORIO}",)
    assert "R$ 12.000,00" in a.explicacao
    assert CNPJ_A not in a.explicacao
    assert "TipoDocumento:TD-INFORME-RENDIMENTOS-PJ" in a.refs
    assert a.status_grafo1 == APROVADO


def test_informe_da_fonte_cobre() -> None:
    assert _v01([linha()], [informe()]) == []


def test_informe_so_com_lucros_da_fonte_cobre_e_de_outro_cnpj_nao() -> None:
    """Revisão do Lince no #165: o informe PJ legível só com lucros é a PRESENÇA do informe
    da fonte (os valores comparáveis são da V08); o mesmo informe de outro CNPJ, não."""
    lucros = [recebido("lucros", natureza="lucros_dividendos", valor=50000.0, imposto=None)]
    de_outra = [recebido("lucros", natureza="lucros_dividendos", cnpj=CNPJ_B, imposto=None)]

    assert _v01([linha()], [informe(lucros)]) == []
    assert _situacoes(_v01([linha()], [informe(de_outra)])) == [("linha-01", "pendente")]


@pytest.mark.parametrize(
    ("doc", "situacao"),
    [
        ({"fatos": [recebido(cnpj=CNPJ_B)]}, "pendente"),  # outro CNPJ
        ({"ano": 2025}, "pendente"),  # informe de outro ano (o período é da V11)
        ({"fatos": [recebido(pessoas=(DEPENDENTE,))]}, "pendente"),  # de outro membro
        ({"fatos": [recebido(pessoas=())]}, None),  # pessoa desconhecida não separa
        ({"fatos": [recebido(pessoas=())], "pessoas": (TITULAR,)}, None),  # EM_NOME_DE
        ({"fatos": [recebido(pessoas=())], "pessoas": (DEPENDENTE,)}, "pendente"),
    ],
)
def test_cobertura_por_cnpj_periodo_e_pessoa(doc: dict[str, Any], situacao: str | None) -> None:
    achados = _v01([linha()], [informe(**doc)])

    assert [a.situacao for a in achados] == ([situacao] if situacao else [])


def test_fonte_de_outro_ano_nao_e_avaliada_e_dossie_sem_ano_e_inconclusivo() -> None:
    assert _v01([linha(ano=2025)]) == []
    # Sem o ano do dossiê nada se cruza (Maestro): inconclusivo, com o motivo, mesmo com informe.
    [a] = _v01([linha()], [informe()], ano=None)
    assert (a.situacao, a.motivo) == ("inconclusivo", SEM_ANO)


# --------------------------------------------------------------------- inconclusivo


@pytest.mark.parametrize(
    ("doc", "situacao"),
    [
        ({"ok": False, "fatos": []}, "inconclusivo"),  # em revisão, emissor desconhecido
        ({"ok": False, "fatos": [], "emissores": (CNPJ_A,)}, "inconclusivo"),
        ({"ok": False, "fatos": [], "emissores": (CNPJ_B,)}, "pendente"),  # é de outra fonte
        ({"ok": False, "fatos": [], "pessoas": (TITULAR,)}, "inconclusivo"),
        # Revisão do Lince no #165: o que comprovadamente não é desta fonte não deixa dúvida.
        ({"ok": False, "fatos": [], "pessoas": (DEPENDENTE,)}, "pendente"),  # outro membro
        ({"ok": True, "fatos": [], "divergente": True}, "pendente"),  # outro período
        ({"ok": False, "fatos": [], "ano": 2025}, "pendente"),
        # legível sem CNPJ nenhum: a fonte não se confirma
        ({"fatos": [recebido(cnpj=None)]}, "inconclusivo"),
    ],
)
def test_informe_sem_a_fonte_confirmada(doc: dict[str, Any], situacao: str) -> None:
    [a] = _v01([linha()], [informe(**doc)])

    assert a.situacao == situacao
    assert (a.motivo is not None) == (situacao == "inconclusivo")
    assert (f"Documento:{INFORME}" in a.documentos) == (situacao == "inconclusivo")


# ------------------------------------------------------- uma fonte por pessoa


def test_titular_e_dependente_da_mesma_fonte_sao_duas_fontes() -> None:
    """Revisão do Lince no #165: com a pessoa de cada relatório, as duas linhas não se somam,
    e o informe do titular só cobre a dele; sobra a do dependente, pelo valor dele."""
    esperados = [
        linha("01", valor=120000.0, pessoas=(TITULAR,)),
        linha("02", valor=80000.0, pessoas=(DEPENDENTE,), documento="s" * 64),
    ]
    informes = [informe([recebido(pessoas=(TITULAR,))])]

    assert len(dados(esperados).esperadas) == 2
    [a] = _v01(esperados, informes)

    assert (a.alvo.rsplit("/", 1)[1], a.situacao) == ("linha-02", "pendente")
    assert "R$ 80.000,00" in a.explicacao


def test_relatorios_sem_dono_conhecido_nao_se_somam() -> None:
    esperados = [linha("01", pessoas=()), linha("02", pessoas=(), documento="s" * 64)]

    assert len(dados(esperados).esperadas) == 2
    # sem pessoa de nenhum lado, o informe cobre as duas (o fallback do dado desconhecido)
    assert _v01(esperados, [informe([recebido(pessoas=())])]) == []


def test_um_achado_por_fonte_com_alvo_no_rendimento_tributavel() -> None:
    linhas = [
        linha("02", natureza=fontes.EXCLUSIVO, codigo="13o", valor=500.0),  # 13º da mesma fonte
        linha("01", valor=7000.0),
        linha("03", valor=3000.0),  # a mesma fonte repetida: soma
        linha("04", cnpj=CNPJ_B),
    ]

    achados = _v01(linhas)

    assert [a.alvo.rsplit("/", 1)[1] for a in achados] == ["linha-01", "linha-04"]
    assert "R$ 10.000,00" in achados[0].explicacao


# ------------------------------------------------- consultas e Grafo 1


async def test_v01_sem_relatorio_do_ecac_nao_roda_nem_le_o_grafo1() -> None:
    leitor = Leitor({fontes.CONSULTA: [bruto([], [informe()])]})

    assert await V01().avaliar(leitor, D) == []
    assert leitor.consultas == [fontes.CONSULTA]


async def test_v01_avalia_pela_consulta_e_pelo_status_do_grafo1() -> None:
    status = {"confronta": [{"tipo": t, "status": "aprovado"} for t in fontes.TIPOS]}
    leitor = Leitor({fontes.CONSULTA: [bruto([linha()])], grafo1.STATUS: [status]})

    [a] = await V01().avaliar(leitor, D)

    # Sem base legal aprovada o achado segue aprovado: o FUNDAMENTA não é pré-condição (Maestro).
    assert a.status_grafo1 == ("aprovado",)


@pytest.mark.parametrize(
    ("confronta", "esperado"),
    [
        ({"TD-A": "aprovado", "TD-B": "aprovado"}, ("aprovado",)),
        ({"TD-A": "aprovado"}, ("aprovado", "proposto")),  # CONFRONTA que falta
        ({"TD-A": "aprovado", "TD-B": "rejeitado"}, ("aprovado", "rejeitado")),
        ({"TD-A": "aprovado", "TD-B": "outro"}, ("aprovado", "proposto")),
    ],
)
async def test_status_dos_confronta_usados(
    confronta: dict[str, str], esperado: tuple[str, ...]
) -> None:
    registro = {"confronta": [{"tipo": t, "status": s} for t, s in confronta.items()]}

    status = await grafo1.status_da_verificacao(
        Leitor({grafo1.STATUS: [registro]}), "V01", ("TD-A", "TD-B")
    )

    assert status == esperado


async def test_verificacao_fora_do_grafo1_nao_comprova_nada() -> None:
    status = await grafo1.status_da_verificacao(Leitor({}), "V01", ("TD-A",))

    assert status == ("proposto",)


def test_dinheiro_e_reais() -> None:
    assert fontes.dinheiro(None) == Decimal("0.00")
    assert fontes.dinheiro(186000.0) == Decimal("186000.00")
    assert fontes.dinheiro(0.1 + 0.2) == Decimal("0.30")
    assert fontes.reais(Decimal("1234567.8")) == "R$ 1.234.567,80"
