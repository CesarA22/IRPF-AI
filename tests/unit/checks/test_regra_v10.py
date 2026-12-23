"""V10 (#132): DARFs, duplicidade, atraso, código e período. Leitor falso, dados SINTÉTICOS."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from irpf_ai.checks.verificador.regras.v03 import V03
from irpf_ai.checks.verificador.regras.v10 import MOTIVO_ATRASO, V10
from tests.unit.checks.test_regra_v03 import RELACAO, _comprovante, _esperado, _Leitor


async def _v10(esperados: list[Any], recebidos: list[Any], **kw: Any) -> list[Any]:
    return await V10().avaliar(_Leitor(esperados, recebidos, **kw), "D")


async def _v03(esperados: list[Any], recebidos: list[Any]) -> list[Any]:
    return await V03().avaliar(_Leitor(esperados, recebidos), "D")


async def test_confere_nao_aponta_inclusive_pago_no_vencimento() -> None:
    assert await _v10([_esperado(1)], [_comprovante(1)]) == []  # sem vencimento: nada a dizer
    no_dia = _comprovante(1, data="2026-06-30", vencimento="2026-06-30")
    assert await _v10([_esperado(1, data="2026-06-30")], [no_dia]) == []  # CONTROLE


async def test_pago_depois_do_vencimento_e_divergente_com_as_datas() -> None:
    atrasado = _comprovante(1, vencimento="2026-06-29")
    (a,) = await _v10([_esperado(1)], [atrasado])
    assert (a.verificacao, a.situacao, a.alvo) == (
        "V10", "divergente", "FatoFiscal:D/documento/rel/linha-01"
    )  # fmt: skip
    assert "pago em 2026-06-30, vencimento em 2026-06-29" in a.explicacao
    assert a.documentos == (f"Documento:{'1' * 64}", f"Documento:{RELACAO}")
    (v,) = a.valores  # o valor do comprovante citado
    assert (v.declarado, v.no_documento, v.confere) == (
        Decimal("1830.00"),
        Decimal("1830.00"),
        True,
    )
    assert "FatoFiscal:D/fato/darf-1" in a.refs
    assert await _v03([_esperado(1)], [atrasado]) == []  # a V03 não aponta: tem comprovante


async def test_codigo_ou_periodo_divergente_e_da_v10_e_nunca_da_v03() -> None:
    for campo, valor, frase in (("codigo", "0246", "código divergente: relação 0190, comprovante 0246"),
                                ("periodo", "2026-04", "período de apuração divergente: relação"
                                                       " 2026-05, comprovante 2026-04")):  # fmt: skip
        comp = _comprovante(1, **{campo: valor})
        (a,) = await _v10([_esperado(1)], [comp])
        assert (a.situacao, frase in a.explicacao) == ("divergente", True), campo
        assert await _v03([_esperado(1)], [comp]) == []  # nenhum alvo nas duas


async def test_duplicidade_aponta_a_guia_com_comprovante_e_a_outra_fica_com_a_v03() -> None:
    # SINT-CT-008: duas linhas iguais em código, período e valor, datas diferentes, um
    # comprovante (da primeira): a V10 aponta a coberta; a V03, a sem comprovante
    linhas = [_esperado(1), _esperado(2, data="2026-04-10")]
    (a,) = await _v10(linhas, [_comprovante(1)])
    assert (a.alvo, a.situacao) == ("FatoFiscal:D/documento/rel/linha-01", "divergente")
    assert "duplicidade: a relação tem 2 linhas" in a.explicacao
    assert "FatoFiscal:D/documento/rel/linha-02" in a.refs
    (p,) = await _v03(linhas, [_comprovante(1)])
    assert (p.alvo, p.situacao) == ("FatoFiscal:D/documento/rel/linha-02", "pendente")


async def test_ambigua_e_sem_comprovante_nao_sao_da_v10() -> None:
    # SINT-CT-004: duas linhas idênticas e um comprovante (ambíguas: inconclusivas na V03)
    assert await _v10([_esperado(1), _esperado(2)], [_comprovante(1)]) == []
    assert await _v10([_esperado(1)], []) == []  # pendente: só a V03
    assert await _v10([_esperado(1, valor=None)], [_comprovante(1)]) == []  # sem valor


async def test_comprovantes_que_discordam_do_atraso_dao_inconclusivo() -> None:
    # duas linhas e dois comprovantes do mesmo código, período e valor, todos no mesmo dia:
    # cada linha é coberta por qualquer um, e só um está atrasado
    linhas = [_esperado(1), _esperado(2)]
    comps = [_comprovante(1, vencimento="2026-07-15"), _comprovante(2, vencimento="2026-06-01")]
    achados = await _v10(linhas, comps)
    # as duas linhas são duplicadas entre si (divergente por duplicidade); o atraso indeciso
    # não vira causa, só a duplicidade
    assert {a.situacao for a in achados} == {"divergente"}
    assert all("pagamento depois" not in a.explicacao for a in achados)
    sozinha = await _v10([_esperado(1)], [_comprovante(1, vencimento="2026-07-15"),
                                          _comprovante(2, vencimento="2026-06-01")])  # fmt: skip
    (s,) = sozinha
    assert (s.situacao, s.motivo) == ("inconclusivo", MOTIVO_ATRASO)


async def test_ancora_rejeitada_ou_sem_tipo_nao_aponta() -> None:
    atrasado = _comprovante(1, vencimento="2026-06-29")
    assert await _v10([_esperado(1)], [atrasado], ancora=[["rejeitado", "aprovado"]]) == []
    (a,) = await _v10([_esperado(1)], [atrasado], ancora=[])  # ausente: proposto (sinaliza)
    assert "proposto" in a.status_grafo1
