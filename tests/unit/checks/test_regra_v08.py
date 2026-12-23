"""V08 (informes contra o relatório de fontes pagadoras do e-CAC), sem banco (#132, ADR 0010)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from irpf_ai.checks.verificador.regras import fontes, grafo1
from irpf_ai.checks.verificador.regras.v08 import SEM_ANO, SEM_BENEFICIARIO, V08
from irpf_ai.checks.verificador.regras.v08 import avaliar_dados as v08
from tests.unit.checks.fontes_ecac import (
    APROVADO,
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


def _v08(esperados: list[Any], informes: list[Any] | None = None, **kw: Any) -> list[Any]:
    return v08(dados(esperados, informes, **kw), D, APROVADO)


# ------------------------------------------------------------------- valores


def test_valores_iguais_nao_apontam() -> None:
    assert _v08([linha()], [informe()]) == []


@pytest.mark.parametrize(("irrf", "diverge"), [(100.01, False), (99.99, False), (100.02, True)])
def test_tolerancia_de_um_centavo(irrf: float, diverge: bool) -> None:
    assert bool(_v08([linha()], [informe([recebido(imposto=irrf)])])) is diverge


def test_divergencia_traz_o_valor_e_as_refs_dos_dois_lados() -> None:
    [a] = _v08([linha(imposto=34900.0)], [informe([recebido(imposto=34100.0)])])

    assert a.situacao == "divergente"
    [v] = a.valores
    assert (v.campo, v.declarado, v.no_documento, v.tolerancia) == (
        "irrf", Decimal("34900.00"), Decimal("34100.00"), Decimal("0.01"),
    )  # fmt: skip
    assert (v.ref_declarado, v.ref_documento) == (
        f"FatoFiscal:{D}/documento/rel/linha-01", f"FatoFiscal:{D}/fato/salario",
    )  # fmt: skip
    assert set(a.documentos) == {f"Documento:{RELATORIO}", f"Documento:{INFORME}"}
    assert "IRRF (R$ 34.900,00 no relatório do e-CAC; R$ 34.100,00 no informe)" in a.explicacao


def test_soma_as_linhas_e_os_informes_da_mesma_fonte() -> None:
    esperados = [linha("01", valor=600.0, imposto=60.0), linha("02", valor=400.0, imposto=40.0)]
    informes = [
        informe([recebido("a", valor=700.0, imposto=70.0, documento="1" * 64)], hash_="1" * 64),
        informe([recebido("b", valor=300.0, imposto=30.0, documento="2" * 64)], hash_="2" * 64),
    ]

    assert _v08(esperados, informes) == []


def test_compara_o_13o_a_parte_e_o_que_falta_vale_zero() -> None:
    esperados = [linha("01"), linha("01-13o", natureza=fontes.EXCLUSIVO, codigo="13o",
                                      valor=5000.0, imposto=None)]  # fmt: skip

    [a] = _v08(esperados, [informe()])

    [v] = a.valores
    assert (v.campo, v.declarado, v.no_documento) == (
        "decimo_terceiro", Decimal("5000.00"), Decimal("0.00"),
    )  # fmt: skip
    assert v.ref_documento == f"Documento:{INFORME}"  # sem 13º no informe: cita o informe
    assert a.alvo == f"FatoFiscal:{D}/documento/rel/linha-01"


def test_informe_da_fonte_so_com_lucros_diverge_no_rendimento_tributavel() -> None:
    """A presença é da V01; nos valores, o tributável do informe só com lucros é zero."""
    lucros = [recebido("lucros", natureza="lucros_dividendos", valor=9000.0, imposto=None)]

    [a] = _v08([linha(valor=40000.0, imposto=0.0)], [informe(lucros)])

    assert [(v.campo, v.no_documento) for v in a.valores] == [("rendimento", Decimal("0.00"))]
    assert a.valores[0].ref_documento == f"Documento:{INFORME}"


def test_lucros_nao_entram_no_rendimento_tributavel() -> None:
    fatos = [recebido(), recebido("lucros", natureza="lucros_dividendos", valor=9000.0)]

    assert _v08([linha()], [informe(fatos)]) == []


def test_divergencia_com_informe_em_duvida_da_fonte_e_inconclusiva() -> None:
    em_revisao = informe(fatos=[], ok=False, hash_="e" * 64)

    [a] = _v08([linha(valor=2000.0)], [informe(), em_revisao])

    assert (a.situacao, a.motivo is not None) == ("inconclusivo", True)
    assert f"Documento:{'e' * 64}" in a.documentos


def test_informe_em_duvida_de_outro_membro_nao_tira_a_divergencia() -> None:
    de_outro = informe(fatos=[], ok=False, hash_="e" * 64, pessoas=(DEPENDENTE,))

    [a] = _v08([linha(valor=2000.0)], [informe(), de_outro])

    assert a.situacao == "divergente"


def test_titular_e_dependente_comparam_cada_um_o_seu() -> None:
    esperados = [linha("01", valor=1000.0), linha("02", valor=500.0, pessoas=(DEPENDENTE,),
                                                  documento="s" * 64)]  # fmt: skip
    informes = [
        informe([recebido("t", valor=1000.0)]),
        informe([recebido("d", valor=500.0, pessoas=(DEPENDENTE,), documento="9" * 64)],
                hash_="9" * 64),
    ]  # fmt: skip

    assert _v08(esperados, informes) == []


# --------------------------------------------------- CNPJ fora do relatório


def test_informe_de_cnpj_fora_do_relatorio_e_divergente_no_fato_recebido() -> None:
    outra = informe([recebido("outra", cnpj=CNPJ_B, valor=900.0, documento="o" * 64)],
                    hash_="o" * 64)  # fmt: skip

    [a] = _v08([linha()], [informe(), outra])

    assert (a.alvo, a.situacao) == (f"FatoFiscal:{D}/fato/outra", "divergente")
    [v] = a.valores
    assert (v.declarado, v.no_documento) == (Decimal("0.00"), Decimal("900.00"))
    assert v.ref_declarado == f"Documento:{RELATORIO}"
    assert set(a.documentos) == {f"Documento:{'o' * 64}", f"Documento:{RELATORIO}"}


@pytest.mark.parametrize(
    ("fato", "doc", "em_revisao"),
    [
        ({"pessoas": ()}, {}, 0),  # pessoa do informe desconhecida: abstém
        ({"pessoas": (DEPENDENTE,)}, {}, 0),  # o relatório é de outro CPF
        ({}, {}, 1),  # relatório do dossiê em revisão: pode faltar fonte
        ({}, {"ano": 2025}, 0),  # informe de outro ano é da V11
        ({}, {"divergente": True}, 0),
        ({"natureza": "lucros_dividendos"}, {}, 0),  # sem rendimento tributável
        ({}, {"ok": False}, 0),  # ilegível
    ],
)
def test_cnpj_fora_do_relatorio_so_com_dado_suficiente(
    fato: dict[str, Any], doc: dict[str, Any], em_revisao: int
) -> None:
    outra = informe([recebido("outra", cnpj=CNPJ_B, documento="o" * 64, **fato)],
                    hash_="o" * 64, **doc)  # fmt: skip

    assert _v08([linha()], [informe(), outra], em_revisao=em_revisao) == []


def test_informe_do_dependente_fora_do_relatorio_do_dependente_diverge() -> None:
    """O CNPJ_B está só no relatório do titular: para a dependente, é fonte ausente."""
    esperados = [
        linha("01"),  # titular, CNPJ_A
        linha("02", pessoas=(DEPENDENTE,), documento="s" * 64),  # dependente, CNPJ_A
        linha("03", cnpj=CNPJ_B),  # titular, CNPJ_B
    ]
    informes = [
        informe([recebido("t")]),
        informe([recebido("d", pessoas=(DEPENDENTE,), documento="9" * 64)], hash_="9" * 64),
        informe([recebido("b", cnpj=CNPJ_B, documento="7" * 64)], hash_="7" * 64),
        informe([recebido("x", cnpj=CNPJ_B, pessoas=(DEPENDENTE,), documento="8" * 64)],
                hash_="8" * 64),
    ]  # fmt: skip

    achados = _v08(esperados, informes)

    assert [(a.alvo.rsplit("/", 1)[1], a.situacao) for a in achados] == [("x", "divergente")]


# ------------------------------ princípios do Maestro (revisão do Lince no #184)


@pytest.mark.parametrize("ordem", ["titular_primeiro", "dependente_primeiro"])
def test_cnpj_fora_cita_so_o_relatorio_do_membro(ordem: str) -> None:
    """Relatório do titular com o CNPJ_B; o da dependente só com o A; informe da dependente do
    B. Diverge, citando SÓ o relatório da dependente, nas duas ordens dos hashes."""
    rel_t, rel_d = ("1" * 64, "2" * 64) if ordem == "titular_primeiro" else ("2" * 64, "1" * 64)
    esperados = [linha("01", cnpj=CNPJ_B, documento=rel_t),
                 linha("02", pessoas=(DEPENDENTE,), documento=rel_d)]  # fmt: skip
    informes = [informe([recebido("x", cnpj=CNPJ_B, pessoas=(DEPENDENTE,), documento="8" * 64)],
                        hash_="8" * 64)]  # fmt: skip

    [a] = _v08(esperados, informes)

    assert (a.alvo, a.situacao) == (f"FatoFiscal:{D}/fato/x", "divergente")
    assert a.valores[0].ref_declarado == f"Documento:{rel_d}"
    assert set(a.documentos) == {f"Documento:{rel_d}", f"Documento:{'8' * 64}"}
    assert f"Documento:{rel_t}" not in a.documentos_confrontados


def test_dossie_sem_ano_nao_cruza_e_cada_fonte_fica_inconclusiva() -> None:
    """Relatório de 2025 com o A, informe de 2024 do B, dossiê sem ano: nada se compara."""
    informes = [informe([recebido("b", cnpj=CNPJ_B, ano=2024)], ano=2024)]

    [a] = _v08([linha(ano=2025)], informes, ano=None)

    assert (a.alvo, a.situacao, a.motivo) == (
        f"FatoFiscal:{D}/documento/rel/linha-01", "inconclusivo", SEM_ANO,
    )  # fmt: skip
    assert a.valores == ()


def test_dossie_sem_ano_e_sem_informe_fica_com_a_v01() -> None:
    assert _v08([linha()], ano=None) == []


def test_relatorio_e_informe_de_anos_diferentes_nunca_se_comparam() -> None:
    informes = [informe([recebido(imposto=1.0)], ano=2025)]

    assert _v08([linha(ano=2026, imposto=500.0)], informes) == []  # é a V01 (outro período)


def test_informe_sem_beneficiario_nao_entra_na_soma_de_ninguem() -> None:
    """Titular e dependente da mesma fonte; o informe do titular sem pessoa (anterior ao #172).
    A dependente não soma o informe dele: as duas fontes ficam inconclusivas, citando-o."""
    esperados = [linha("01", valor=5000.0, imposto=500.0),
                 linha("02", valor=9000.0, imposto=900.0, pessoas=(DEPENDENTE,),
                       documento="s" * 64)]  # fmt: skip
    legado = informe([recebido("t", valor=5000.0, imposto=500.0, pessoas=())])
    da_filha = informe([recebido("d", valor=9000.0, imposto=900.0, pessoas=(DEPENDENTE,),
                                 documento="9" * 64)], hash_="9" * 64)  # fmt: skip

    achados = _v08(esperados, [legado, da_filha])

    assert [(a.alvo.rsplit("/", 1)[1], a.situacao, a.motivo) for a in achados] == [
        ("linha-01", "inconclusivo", SEM_BENEFICIARIO),
        ("linha-02", "inconclusivo", SEM_BENEFICIARIO),
    ]
    for a in achados:
        assert f"Documento:{INFORME}" in a.documentos
        assert all(v.no_documento != Decimal("14000.00") for v in a.valores)  # nada somado
    assert achados[1].valores == ()  # a da dependente bate sem o legado


def test_controle_com_as_duas_pessoas_identificadas_nao_aponta() -> None:
    esperados = [linha("01", valor=5000.0, imposto=500.0),
                 linha("02", valor=9000.0, imposto=900.0, pessoas=(DEPENDENTE,),
                       documento="s" * 64)]  # fmt: skip
    informes = [
        informe([recebido("t", valor=5000.0, imposto=500.0)]),
        informe([recebido("d", valor=9000.0, imposto=900.0, pessoas=(DEPENDENTE,),
                          documento="9" * 64)], hash_="9" * 64),
    ]  # fmt: skip

    assert _v08(esperados, informes) == []


# ------------------------------------------------- consulta e Grafo 1


async def test_sem_relatorio_do_ecac_nao_roda_nem_le_o_grafo1() -> None:
    leitor = Leitor({fontes.CONSULTA: [bruto([], [informe()])]})

    assert await V08().avaliar(leitor, D) == []
    assert leitor.consultas == [fontes.CONSULTA]


async def test_avalia_pela_consulta_e_pelo_status_dos_confronta() -> None:
    status = {"confronta": [{"tipo": t, "status": "aprovado"} for t in fontes.TIPOS]}
    leitor = Leitor({fontes.CONSULTA: [bruto([linha(imposto=500.0)], [informe()])],
                     grafo1.STATUS: [status]})  # fmt: skip

    [a] = await V08().avaliar(leitor, D)

    assert (a.situacao, a.status_grafo1) == ("divergente", ("aprovado",))
    assert TITULAR not in a.explicacao
