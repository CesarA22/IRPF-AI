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
    assert "duplicidade: 2 guias distintas" in a.explicacao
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


async def test_segunda_via_com_o_mesmo_numero_nao_e_duplicidade() -> None:
    # revisão do Coruja (#190, item 1): a mesma guia em duas relações (segunda via), com dois
    # comprovantes, é UM pagamento; dois números distintos continuam sendo duplicidade
    numero = "11.22.33333.4444444-5"
    linhas = [_esperado(1, numero=numero),
              _esperado(2, numero=numero, relacao="s" * 64)]  # fmt: skip
    comps = [_comprovante(1), _comprovante(2)]
    assert await _v10(linhas, comps) == []
    outra = [_esperado(1, numero=numero), _esperado(2, numero="99.88.77777.6666666-5")]
    assert {a.situacao for a in await _v10(outra, comps)} == {"divergente"}


async def test_duplicidade_cita_a_relacao_de_onde_saiu_a_irma() -> None:
    # item 2: guias de números distintos em duas relações; FUNDAMENTADO_EM cita as duas
    segunda = "s" * 64
    linhas = [_esperado(1, numero="1"), _esperado(2, numero="2", relacao=segunda)]
    (a, b) = await _v10(linhas, [_comprovante(1), _comprovante(2)])
    for achado in (a, b):
        assert {f"Documento:{RELACAO}", f"Documento:{segunda}"} <= set(achado.documentos)
        assert len(achado.documentos) == len(set(achado.documentos))


async def test_atraso_so_com_todas_as_alternativas_comprovadas() -> None:
    # item 3: dois comprovantes igualmente possíveis, um sem vencimento e o outro vencido
    sem_venc, vencido = _comprovante(1), _comprovante(2, vencimento="2026-06-01")
    (a,) = await _v10([_esperado(1)], [sem_venc, vencido])
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_ATRASO)
    (a,) = await _v10([_esperado(1)], [vencido, sem_venc])  # a ordem não muda nada
    assert a.situacao == "inconclusivo"
    # com uma duplicidade comprovada, ela basta, sem atribuir atraso nem data
    linhas = [_esperado(1, numero="1"), _esperado(2, numero="2", data="2026-06-30")]
    for achado in await _v10(linhas, [sem_venc, vencido]):
        assert "duplicidade" in achado.explicacao
        assert "vencimento" not in achado.explicacao
        assert "None" not in achado.explicacao


async def test_duplicidade_conta_guias_distintas_com_segunda_via() -> None:
    # revisão do Coruja (#190, rodada 2): CT-008 com a segunda via da relação e do comprovante.
    # As duas relações têm as guias A e B (números distintos); A tem comprovante, B não. Para A,
    # as duas cópias de B são irmãs citadas, mas são UMA guia: 2 guias, nas duas ordens.
    segunda = "s" * 64
    a1, b1 = _esperado(1, numero="A"), _esperado(2, numero="B", data="2026-04-10")
    a2 = _esperado(3, numero="A", relacao=segunda)
    b2 = _esperado(4, numero="B", data="2026-04-10", relacao=segunda)
    comps = [_comprovante(1), _comprovante(2)]  # o comprovante de A e a segunda via dele
    for linhas in ([a1, b1, a2, b2], [b2, a2, b1, a1]):
        achados = await _v10(linhas, comps)
        assert {x.alvo.rsplit("/", 1)[1] for x in achados} == {"linha-01", "linha-03"}
        for x in achados:
            assert "duplicidade: 2 guias distintas" in x.explicacao, x.explicacao
            assert {f"Documento:{RELACAO}", f"Documento:{segunda}"} <= set(x.documentos)
            assert {
                "FatoFiscal:D/documento/rel/linha-02",
                "FatoFiscal:D/documento/rel/linha-04",
            } <= set(x.refs)
