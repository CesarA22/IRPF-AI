"""V01 (fontes pagadoras do e-CAC sem informe) e a base comum das regras do e-CAC, sem banco
(#132, ADR 0010)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from irpf_ai.checks.verificador.regras import fontes, grafo1
from irpf_ai.checks.verificador.regras.v01 import V01
from irpf_ai.checks.verificador.regras.v01 import avaliar_dados as v01
from tests.unit.checks.fontes_ecac import (
    APROVADO,
    CNPJ_A,
    CNPJ_B,
    CONJUGE,
    D,
    Leitor,
    dados,
    informe,
    linha,
)


def test_v01_fonte_sem_informe_e_pendente_e_cita_o_relatorio() -> None:
    [a] = v01(dados([linha(valor=12000.0)]), D, APROVADO)

    assert (a.alvo, a.situacao) == (f"FatoFiscal:{D}/documento/rel/linha-01", "pendente")
    assert a.documentos == ("Documento:" + "r" * 64,)
    assert "R$ 12.000,00" in a.explicacao
    assert CNPJ_A not in a.explicacao
    assert "TipoDocumento:TD-INFORME-RENDIMENTOS-PJ" in a.refs
    assert a.status_grafo1 == APROVADO


def test_v01_informe_casado_nao_aponta() -> None:
    assert v01(dados([linha()], [informe()]), D, APROVADO) == []


@pytest.mark.parametrize(
    ("recebido", "situacao"),
    [
        ({"cnpj": CNPJ_B}, "pendente"),  # outro CNPJ não casa
        ({"ano": 2025}, "pendente"),  # informe de outro ano não casa (o período é da V11)
        ({"pessoas": (CONJUGE,)}, "pendente"),  # informe de outra pessoa não casa
        ({"pessoas": ()}, None),  # pessoa desconhecida não separa
        ({"ano": None}, None),  # sem ano, vale o do dossiê
    ],
)
def test_v01_casamento_por_cnpj_ano_e_pessoa(
    recebido: dict[str, Any], situacao: str | None
) -> None:
    achados = v01(dados([linha()], [informe(**recebido)]), D, APROVADO)

    assert [a.situacao for a in achados] == ([situacao] if situacao else [])


def test_v01_fonte_de_outro_ano_ou_dossie_sem_ano_nao_e_avaliada() -> None:
    assert v01(dados([linha(ano=2025)]), D, APROVADO) == []
    assert v01(dados([linha()], ano=None), D, APROVADO) == []


@pytest.mark.parametrize(
    ("emissores", "situacao"),
    [([], "inconclusivo"), ([CNPJ_A], "inconclusivo"), ([CNPJ_B], "pendente")],
)
def test_v01_informe_ilegivel_que_pode_ser_da_fonte_e_inconclusivo(
    emissores: list[str], situacao: str
) -> None:
    sem_fato = [{"hash": "e" * 64, "emissores": emissores}]

    [a] = v01(dados([linha()], sem_fato=sem_fato), D, APROVADO)

    assert a.situacao == situacao
    assert (a.motivo is not None) == (situacao == "inconclusivo")
    assert (("Documento:" + "e" * 64) in a.documentos) == (situacao == "inconclusivo")


def test_v01_um_achado_por_fonte_com_alvo_no_rendimento_tributavel() -> None:
    linhas = [
        linha("02", natureza=fontes.EXCLUSIVO, valor=500.0),  # 13º da mesma fonte
        linha("01", valor=7000.0),
        linha("03", valor=3000.0),  # mesma fonte repetida: soma
        linha("04", cnpj=CNPJ_B),
    ]

    achados = v01(dados(linhas), D, APROVADO)

    assert [a.alvo.rsplit("/", 1)[1] for a in achados] == ["linha-01", "linha-04"]
    assert "R$ 10.000,00" in achados[0].explicacao


async def test_v01_sem_relatorio_do_ecac_nao_roda_nem_le_o_grafo1() -> None:
    vazio = {"ano": 2026, "esperados": [], "recebidos": [informe()],
             "informes_sem_fato": [], "relatorios_em_revisao": 0}  # fmt: skip
    leitor = Leitor({fontes.CONSULTA: [vazio]})

    assert await V01().avaliar(leitor, D) == []
    assert leitor.consultas == [fontes.CONSULTA]


async def test_v01_avalia_pela_consulta_e_pelo_status_do_grafo1() -> None:
    dados = {"ano": 2026, "esperados": [linha()], "recebidos": [],
             "informes_sem_fato": [], "relatorios_em_revisao": 0}  # fmt: skip
    status = {"confronta": [{"tipo": t, "status": "aprovado"} for t in fontes.TIPOS],
              "base_aprovada": False}  # fmt: skip
    leitor = Leitor({fontes.CONSULTA: [dados], grafo1.STATUS: [status]})

    [a] = await V01().avaliar(leitor, D)

    assert a.status_grafo1 == ("aprovado", "proposto")  # sem base legal aprovada


@pytest.mark.parametrize(
    ("confronta", "base", "esperado"),
    [
        ({"TD-A": "aprovado", "TD-B": "aprovado"}, True, ("aprovado",)),
        ({"TD-A": "aprovado", "TD-B": "aprovado"}, False, ("aprovado", "proposto")),
        ({"TD-A": "aprovado"}, True, ("aprovado", "proposto")),  # CONFRONTA que falta
        ({"TD-A": "aprovado", "TD-B": "rejeitado"}, True, ("aprovado", "rejeitado")),
        ({"TD-A": "aprovado", "TD-B": "outro"}, True, ("aprovado", "proposto")),
    ],
)
async def test_status_do_grafo1_dos_confronta_e_da_base_legal(
    confronta: dict[str, str], base: bool, esperado: tuple[str, ...]
) -> None:
    linha = {"confronta": [{"tipo": t, "status": s} for t, s in confronta.items()],
             "base_aprovada": base}  # fmt: skip

    status = await grafo1.status_da_verificacao(
        Leitor({grafo1.STATUS: [linha]}), "V01", D, ("TD-A", "TD-B")
    )

    assert status == esperado


async def test_verificacao_fora_do_grafo1_nao_comprova_nada() -> None:
    status = await grafo1.status_da_verificacao(Leitor({}), "V01", D, ("TD-A",))

    assert status == ("proposto",)


def test_dinheiro_e_reais() -> None:
    assert fontes.dinheiro(None) == Decimal("0.00")
    assert fontes.dinheiro(186000.0) == Decimal("186000.00")
    assert fontes.dinheiro(0.1 + 0.2) == Decimal("0.30")
    assert fontes.reais(Decimal("1234567.8")) == "R$ 1.234.567,80"
