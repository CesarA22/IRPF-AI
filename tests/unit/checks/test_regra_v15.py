"""V15 (#132): rendimentos totais acima de R$ 600 mil. Leitor falso, dados SINTÉTICOS."""

from __future__ import annotations

import random
import re
from collections.abc import Sequence
from decimal import Decimal
from itertools import pairwise, permutations, product
from typing import Any

import pytest

from irpf_ai.agents.extrator.grafo import _FATOS
from irpf_ai.checks.verificador.contrato import ATENCAO, Achado
from irpf_ai.checks.verificador.regras import v15
from irpf_ai.checks.verificador.regras.fontes import reais
from irpf_ai.checks.verificador.regras.lucros import ATA
from irpf_ai.checks.verificador.regras.v15 import (
    AMBIGUOS,
    CONSULTA,
    DEDUZIDOS,
    DEMONSTRACOES,
    DUVIDAS,
    EXTRATO_EXTERIOR,
    FORA,
    INFORME_FINANCEIRO,
    INFORME_PJ,
    MAX_DIVISOES,
    MOTIVO_DUVIDA,
    SOMA,
    V15,
)
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec

APROVADO = ["aprovado", "aprovado"]
TIPOS = {
    INFORME_PJ: APROVADO,
    INFORME_FINANCEIRO: APROVADO,
    EXTRATO_EXTERIOR: APROVADO,
    DEMONSTRACOES: ["proposto", "aprovado"],  # como no seed: o consultor ainda não aprovou
}
BETA, OMEGA, GAMA = "11111111000111", "22222222000122", "33333333000133"
TITULAR = {"id": "pseudo-titular", "titular": True, "dependente": False}
DEPENDENTE = {"id": "pseudo-dependente", "titular": False, "dependente": True}
DE_FORA = {"id": "outra", "titular": False, "dependente": False}
PJ = "rendimento_tributavel_pj"
LUCROS = "lucros_dividendos"
CONTROLADA = "lucro_controlada_exterior"
EXTERIOR = "aplicacao_exterior_14754"
FEVEREIRO, MES, MARCO, MARCO_20 = "2026-02", "2026-03", "2026-03-10", "2026-03-20"
ABRIL, MAIO = "2026-04-10", "2026-05-10"


def _h(n: int) -> str:
    return str(n) * 64


class _Leitor:
    def __init__(self, fatos: list[Any], *, tipos: Any = None, rejeitados: Any = (),
                 atas: Any = (), ata_aprovada: bool = True, ano: int | None = 2026,
                 limite: str | None = "600000.0", vazio: bool = False) -> None:  # fmt: skip
        self.linha = {
            "limite": limite, "ano": ano, "fatos": fatos, "atas": list(atas),
            "ata_aprovada": ata_aprovada, "rejeitados": list(rejeitados),
            "tipos": [{"tipo": t, "status": s} for t, s in (tipos or TIPOS).items()],
        }  # fmt: skip
        self.vazio = vazio
        self.chamadas: list[Any] = []

    async def read(self, cypher: str, params: Any = None, **_: Any) -> list[Any]:
        assert cypher == CONSULTA
        self.chamadas.append(params)
        return [] if self.vazio else [self.linha]


def _fato(chave: str, valor: str | None, natureza: str | None = PJ, *, docs: Any = ((1, INFORME_PJ),),
          cnpj: str | None = BETA, data: str | None = None, ano: int | None = None,
          pessoas: Any = (TITULAR,)) -> dict[str, Any]:  # fmt: skip
    """``docs``: ``(n, tipo)`` do ano do dossiê, ou ``(n, tipo, ano)`` (``None``: sem ano)."""
    return {"id": f"D/fato/{chave}", "natureza": natureza, "valor": valor, "ano": ano,
            "data": data, "periodo": None, "cnpjs": [cnpj] if cnpj else [],
            "pessoas": list(pessoas),
            "documentos": [{"hash": _h(d[0]), "tipo": d[1], "ano": d[2] if len(d) > 2 else 2026}
                           for d in docs]}  # fmt: skip


async def _v15(*fatos: Any, **kw: Any) -> list[Achado]:
    return await V15().avaliar(_Leitor(list(fatos), **kw), "D")  # type: ignore[arg-type]


async def _um(*fatos: Any, **kw: Any) -> Achado:
    (a,) = await _v15(*fatos, **kw)
    return a


# --------------------------------------------------------------------------- limite e caso


async def test_acima_do_limite_com_suporte_e_sinalizado_sem_motivo() -> None:
    a = await _um(
        _fato("sal", "400000.00"), _fato("luc", "250000.00", LUCROS, docs=[(2, INFORME_PJ)])
    )
    assert (a.verificacao, a.alvo, a.situacao, a.motivo) == ("V15", "Dossie:D", ATENCAO, None)
    assert "R$ 600.000,00" in a.explicacao  # valores no formato brasileiro
    assert "R$ 650.000,00" in a.explicacao
    assert "que a PoC não calcula; revisão humana" in a.explicacao
    assert a.documentos == (f"Documento:{_h(1)}", f"Documento:{_h(2)}")
    assert a.refs == (
        "FatoFiscal:D/fato/luc",
        "FatoFiscal:D/fato/sal",
        f"TipoDocumento:{INFORME_PJ}",
    )
    assert (a.status_grafo1, a.vinculos) == ((), ())  # nada proposto na conclusão


@pytest.mark.parametrize(("valor", "aponta"), [("600000.00", False), ("600000.01", True)])
async def test_o_limite_e_estrito(valor: str, aponta: bool) -> None:
    assert bool(await _v15(_fato("sal", valor))) is aponta


async def test_o_limite_e_estrito_em_cada_parcela() -> None:
    # a parcela certa em exatos R$ 600 mil não passa: quem decide é a outra parcela
    exato = _fato("sal", "600000.00")
    duvida = await _um(exato, _fato("x", "0.01", "rendimento_isento"))
    assert duvida.situacao == "inconclusivo"
    proposta = await _um(exato, _fato("bvi", "0.01", CONTROLADA, docs=[(3, DEMONSTRACOES)]))
    assert (proposta.situacao, proposta.status_grafo1) == (ATENCAO, ("proposto",))


async def test_o_limite_vem_do_grafo_e_sem_ele_vale_o_da_lei() -> None:
    assert await _v15(_fato("sal", "700000.00"), limite="800000.0") == []
    assert (await _um(_fato("sal", "700000.00"), limite=None)).situacao == ATENCAO


# --------------------------------------------------------------------------- suporte


async def test_rendimento_somado_sem_documento_de_suporte_e_pendente() -> None:
    a = await _um(
        _fato("sal", "400000.00"), _fato("jcp", "250000.00", "rendimento_exclusivo", docs=())
    )
    assert (a.situacao, a.motivo) == ("pendente", None)
    falta = (
        f"Falta documento de suporte de: rendimento exclusivo, R$ 250.000,00 ({INFORME_FINANCEIRO})"
    )
    assert falta in a.explicacao
    assert f"TipoDocumento:{INFORME_FINANCEIRO}" in a.refs


async def test_demonstracoes_da_controlada_propostas_nao_sao_cobradas() -> None:
    # decisão do Maestro (f): entra na soma; o documento, só com o CONFRONTA aprovado
    fatos = [_fato("sal", "500000.00"), _fato("bvi", "410000.00", CONTROLADA, docs=())]
    assert (await _um(*fatos)).situacao == ATENCAO
    aprovadas = {**TIPOS, DEMONSTRACOES: APROVADO}
    a = await _um(*fatos, tipos=aprovadas)
    assert a.situacao == "pendente"
    assert f"lucro de controlada no exterior, R$ 410.000,00 ({DEMONSTRACOES})" in a.explicacao


async def test_fonte_proposta_entra_na_soma_mas_nao_decide_sozinha() -> None:
    bvi = _fato("bvi", "410000.00", CONTROLADA, docs=[(3, DEMONSTRACOES)], cnpj=None)
    # o CT-006: a parcela certa já passa do limite; a proposta soma e aparece como proposta
    a = await _um(_fato("sal", "971000.00"), bvi)
    assert (a.situacao, a.status_grafo1, a.vinculos) == (ATENCAO, (), ())
    assert "Soma dos rendimentos do ano: R$ 1.381.000,00" in a.explicacao
    assert (
        f"R$ 410.000,00 são de documento de tipo ainda proposto para a V15 ({DEMONSTRACOES})"
        in (a.explicacao)
    )
    assert "sem eles, R$ 971.000,00, já acima do limite" in a.explicacao
    assert f"TipoDocumento:{DEMONSTRACOES}" not in a.refs  # a conclusão não depende dele
    assert "FatoFiscal:D/fato/bvi" in a.refs
    # só passa com ela: o vínculo proposto vai junto, e o motor deixa nos sinalizados
    b = await _um(_fato("sal", "300000.00"), bvi)
    assert (b.situacao, b.status_grafo1) == (ATENCAO, ("proposto",))
    (v,) = b.vinculos
    assert (v.relacao, v.para, v.status) == (
        "CONFRONTA",
        f"TipoDocumento:{DEMONSTRACOES}",
        "proposto",
    )
    assert "o total só passa do limite com eles" in b.explicacao


async def test_tipo_fora_do_confronta_conta_como_proposto() -> None:
    carne = _fato("alug", "700000.00", "rendimento_tributavel_pf_exterior",
                  docs=[(4, "TD-COMPROVANTE-CARNE-LEAO")], cnpj=None)  # fmt: skip
    a = await _um(carne)
    assert (a.situacao, a.status_grafo1) == (ATENCAO, ("proposto",))  # tem documento: não falta


@pytest.mark.parametrize(
    "rejeicao",
    [{"rejeitados": [INFORME_PJ]}, {"tipos": {**TIPOS, INFORME_PJ: ["rejeitado", "aprovado"]}}],
)
async def test_fato_sustentado_so_por_tipo_rejeitado_nao_soma_nem_e_citado(rejeicao: Any) -> None:
    luc = _fato("luc", "720000.00", LUCROS)
    assert await _v15(luc, **rejeicao) == []
    ext = _fato("ext", "650000.00", "aplicacao_exterior_14754", docs=[(5, EXTRATO_EXTERIOR)])
    a = await _um(luc, ext, **rejeicao)
    assert a.refs == ("FatoFiscal:D/fato/ext", f"TipoDocumento:{EXTRATO_EXTERIOR}")
    assert a.documentos == (f"Documento:{_h(5)}",)


# --------------------------------------------------------------------------- o que soma


def _ata(n: int, *cnpjs: str) -> dict[str, Any]:
    return {"hash": _h(n), "cnpjs": list(cnpjs)}


async def test_lucro_com_ata_da_empresa_que_pagou_e_deduzido() -> None:
    sal, luc = _fato("sal", "500000.00"), _fato("luc", "180000.00", LUCROS, docs=[(2, INFORME_PJ)])
    assert await _v15(sal, luc, atas=[_ata(7, BETA)]) == []  # inc. XII
    assert (await _um(sal, luc, atas=[_ata(7, OMEGA)])).situacao == ATENCAO
    # ainda acima do limite: o texto diz quanto saiu, e a ata é citada
    a = await _um(_fato("sal", "900000.00"), luc, atas=[_ata(7, BETA)])
    assert "Já sem R$ 180.000,00 de lucros com ata" in a.explicacao
    assert {f"Documento:{_h(7)}", f"TipoDocumento:{ATA}", luc_ref()} <= {*a.documentos, *a.refs}


def luc_ref(chave: str = "luc") -> str:
    return f"FatoFiscal:D/fato/{chave}"


async def test_ata_de_outra_empresa_nao_deduz_nem_quando_o_fato_saiu_dela() -> None:
    # revisão do Coruja (#218, item 2): só o EMITIDO_POR da ata mudou, da Beta para a Boreal
    sal = _fato("sal", "500000.00")
    luc = _fato("luc", "180000.00", LUCROS, docs=[(2, INFORME_PJ), (7, ATA)])
    assert await _v15(sal, luc, atas=[_ata(7, BETA)]) == []  # controle: a ata da própria Beta
    a = await _um(sal, luc, atas=[_ata(7, OMEGA)])
    assert (a.situacao, "R$ 680.000,00" in a.explicacao) == (ATENCAO, True)


async def test_ata_que_nao_da_para_conferir_deixa_em_duvida() -> None:
    sal = _fato("sal", "500000.00")
    luc = _fato("luc", "180000.00", LUCROS, docs=[(2, INFORME_PJ), (7, ATA)])
    sem_cnpj = _fato("luc", "180000.00", LUCROS, docs=[(2, INFORME_PJ), (7, ATA)], cnpj=None)
    solto = _fato("luc", "180000.00", LUCROS, docs=[(2, INFORME_PJ)])
    for fato, kw in ((luc, {"atas": [_ata(7)]}),  # a ata não identifica a empresa
                     (solto, {"atas": [_ata(7)]}),  # nem precisa estar ligada ao fato
                     (sem_cnpj, {"atas": [_ata(7, BETA)]}),  # o fato não identifica a empresa
                     (luc, {"atas": [_ata(7, BETA)], "ata_aprovada": False})):  # tipo só proposto  # fmt: skip
        a = await _um(sal, fato, **kw)
        assert a.situacao == "inconclusivo"
        assert DUVIDAS["ata"] in a.explicacao
        assert f"Documento:{_h(7)}" in a.documentos  # citada, para o consultor abrir
    # com o tipo da ata rejeitado, ela não existe para a regra: o lucro soma
    b = await _um(sal, luc, atas=[_ata(7, BETA)], ata_aprovada=False, rejeitados=[ATA])
    assert b.situacao == ATENCAO
    assert f"Documento:{_h(7)}" not in b.documentos


@pytest.mark.parametrize(("ano", "deduz"), [(2026, True), (2028, True), (2029, False)])
async def test_a_ata_so_deduz_pagamento_de_2026_a_2028(ano: int, deduz: bool) -> None:
    # inc. XII, c, 1 (sugestão do Coruja, #218, item 6)
    sal = _fato("sal", "500000.00", docs=[(1, INFORME_PJ, None)])
    luc = _fato("luc", "180000.00", LUCROS, docs=[(2, INFORME_PJ, None)])
    assert (await _v15(sal, luc, atas=[_ata(7, BETA)], ano=ano) == []) is deduz


async def test_o_valor_deduzido_nao_conta_a_mesma_renda_duas_vezes() -> None:
    # revisão do Coruja (#218, item 3): R$ 720 mil e R$ 50 mil datados, o informe anual dos
    # mesmos R$ 770 mil e a segunda via dele
    pagos = [_fato("abr", "720000.00", LUCROS, docs=[(2, INFORME_PJ)], data="2026-04-15"),
             _fato("jun", "50000.00", LUCROS, docs=[(3, INFORME_PJ)], data="2026-06-10")]  # fmt: skip
    anuais = [
        _fato(c, "770000.00", LUCROS, docs=[(n, INFORME_PJ)]) for c, n in (("a", 4), ("b", 5))
    ]
    a = await _um(_fato("sal", "700000.00"), *pagos, *anuais, atas=[_ata(7, BETA)])
    assert "Já sem R$ 770.000,00 de lucros com ata" in a.explicacao
    assert "Soma dos rendimentos do ano: R$ 700.000,00" in a.explicacao
    assert {luc_ref(c) for c in ("abr", "jun", "a", "b")} <= set(a.refs)  # todos citados
    assert {f"Documento:{_h(n)}" for n in (2, 3, 4, 5, 7)} <= set(a.documentos)


@pytest.mark.parametrize("natureza", sorted(DEDUZIDOS | FORA))
async def test_deduzidos_e_o_que_nao_e_rendimento_nao_somam(natureza: str) -> None:
    assert await _v15(_fato("sal", "500000.00"), _fato("x", "900000.00", natureza)) == []


@pytest.mark.parametrize("natureza", [*sorted(AMBIGUOS), "natureza_nova", None])
async def test_natureza_que_a_soma_nao_classifica_so_deixa_inconclusivo(natureza: Any) -> None:
    sal = _fato("sal", "500000.00")
    assert await _v15(sal, _fato("x", "100000.00", natureza)) == []  # nem com ela passa
    a = await _um(sal, _fato("x", "100000.01", natureza))
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_DUVIDA)
    assert "FatoFiscal:D/fato/x" in a.refs
    # a parcela certa passa sozinha: a dúvida não segura o achado nem entra no total
    b = await _um(_fato("sal", "700000.00"), _fato("x", "100000.00", natureza))
    assert b.situacao == ATENCAO
    assert "R$ 700.000,00" in b.explicacao


async def test_outro_ano_nao_soma_com_certeza() -> None:
    sal = _fato("sal", "500000.00")
    # o próprio fato é de outro ano (a data ou o ano lido do informe): fora
    assert await _v15(sal, _fato("v", "300000.00", LUCROS, data="2025-12-20")) == []
    assert await _v15(sal, _fato("v", "300000.00", LUCROS, ano=2025)) == []
    # com data, vale o ano do pagamento, e não o do informe de onde ele foi lido
    janeiro = _fato("v", "300000.00", LUCROS, data="2026-01-10", ano=2025)
    assert (await _um(sal, janeiro)).situacao == ATENCAO
    # só o documento é de outro ano: dúvida; o documento sem ano vale
    velho = _fato("v", "300000.00", LUCROS, docs=[(2, INFORME_PJ, 2025)])
    assert (await _um(sal, velho)).situacao == "inconclusivo"
    sem_ano = _fato("v", "300000.00", LUCROS, docs=[(2, INFORME_PJ, None)])
    assert (await _um(sal, sem_ano)).situacao == ATENCAO
    # a data do fato é do ano: a renda é certa, e o documento de outro ano não a suporta
    datado = _fato("v", "300000.00", LUCROS, docs=[(2, INFORME_PJ, 2025)], data="2026-03-10")
    a = await _um(sal, datado)
    assert a.situacao == "pendente"
    assert "lucros e dividendos, R$ 300.000,00" in a.explicacao
    assert f"Documento:{_h(2)}" not in a.documentos


async def test_beneficiario_de_fora_fica_em_duvida_e_o_dependente_soma_com_aviso() -> None:
    sal = _fato("sal", "400000.00")
    fora = _fato("x", "400000.00", LUCROS, docs=[(2, INFORME_PJ)], pessoas=[DE_FORA])
    assert (await _um(sal, fora)).situacao == "inconclusivo"
    sem_dono = _fato("x", "400000.00", LUCROS, docs=[(2, INFORME_PJ)], pessoas=())
    assert DUVIDAS["beneficiario"] in (await _um(sal, sem_dono)).explicacao
    a = await _um(sal, _fato("d", "300000.00", docs=[(3, INFORME_PJ)], pessoas=[DEPENDENTE]))
    assert a.situacao == ATENCAO
    assert "R$ 700.000,00. Inclui R$ 300.000,00 de dependentes." in a.explicacao
    assert "dependentes" not in (await _um(_fato("sal", "700000.00"))).explicacao


async def test_segunda_via_do_informe_nao_soma_de_novo() -> None:
    sal = _fato("sal", "400000.00")
    a = await _um(sal, _fato("sal2", "400000.00", docs=[(3, INFORME_PJ)]))
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_DUVIDA)
    assert f"R$ 400.000,00 {DUVIDAS['repetido']}" in a.explicacao
    # o valor é comparado em Decimal, seja como for que o grafo o escreva
    assert (await _um(sal, _fato("sal2", "400000", docs=[(3, INFORME_PJ)]))).situacao == a.situacao
    # também sem CNPJ (o extrato do exterior), e com a declaração de um lado: fica o documento
    ext = _fato(
        "z", "400000.00", "aplicacao_exterior_14754", cnpj=None, docs=[(5, EXTRATO_EXTERIOR)]
    )
    de_novo = _fato("a", "400000.00", "aplicacao_exterior_14754", cnpj=None, docs=())
    b = await _um(ext, de_novo)
    assert b.situacao == "inconclusivo"
    c = await _um(ext, de_novo, _fato("sal", "300000.00"))
    assert c.situacao == ATENCAO  # não cobra o documento da repetida
    assert "Fora da soma, por não contar com certeza: R$ 400.000,00" in c.explicacao
    # o mesmo pagamento em dois documentos: mesma data e mesmo valor
    pago = [_fato(x, "400000.00", LUCROS, docs=[(n, INFORME_PJ)], data="2026-03-10")
            for x, n in (("p", 1), ("q", 2))]  # fmt: skip
    assert (await _um(*pago)).situacao == "inconclusivo"
    # controles: outra empresa, outro beneficiário ou outro dia não são segunda via
    for outro in (_fato("b", "400000.00", docs=[(3, INFORME_PJ)], cnpj=OMEGA),
                  _fato("b", "400000.00", docs=[(3, INFORME_PJ)], pessoas=[DEPENDENTE])):  # fmt: skip
        assert (await _um(sal, outro)).situacao == ATENCAO
    outro_dia = _fato("r", "400000.00", LUCROS, docs=[(3, INFORME_PJ)], data="2026-03-11")
    assert (await _um(pago[0], outro_dia)).situacao == ATENCAO


async def test_a_mesma_renda_com_valores_diferentes_conta_a_maior_leitura() -> None:
    """Declarada x informe, informe x retificado, pagamento x comprovante: é a mesma renda da
    mesma empresa, lida duas vezes. A diferença entre os valores é da V08."""
    com_data = {"natureza": LUCROS, "data": "2026-03-10"}
    pares = [
        (_fato("d", "350000.00", docs=()), _fato("i", "340000.00")),
        (_fato("d", "340000.00", docs=()), _fato("i", "350000.00")),
        (_fato("d", "350000.00", docs=(), cnpj=None), _fato("i", "340000.00", cnpj=None)),
        (_fato("i", "350000.00"), _fato("r", "340000.00", docs=[(2, INFORME_PJ)])),
        (
            _fato("i", "350000.00", cnpj=None),
            _fato("r", "340000.00", cnpj=None, docs=[(2, INFORME_PJ)]),
        ),
        (_fato("d", "350000.00", docs=(), **com_data), _fato("i", "340000.00", **com_data)),
        (
            _fato("i", "350000.00", **com_data),
            _fato("r", "340000.00", docs=[(2, INFORME_PJ)], **com_data),
        ),
    ]
    for par in pares:
        a = await _um(*par)
        assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_DUVIDA), par
        assert "Soma dos rendimentos do ano: R$ 350.000,00" in a.explicacao, par
    # o total do mês num documento já inclui o pagamento datado do outro
    mes = {**_fato("m", "350000.00", LUCROS), "periodo": "2026-03"}
    dia = _fato("i", "350000.00", docs=[(2, INFORME_PJ)], **com_data)
    assert (await _um(mes, dia)).situacao == "inconclusivo"
    # cada empresa na sua maior leitura (de uma é o informe, da outra é a declaração), e mais o
    # pagamento de outra data, que não diz de quem é
    duas = [
        _fato("d1", "340000.00", docs=(), **com_data), _fato("i1", "350000.00", **com_data),
        _fato("d2", "300000.00", docs=(), cnpj=OMEGA, **com_data),
        _fato("i2", "290000.00", docs=[(2, INFORME_PJ)], cnpj=OMEGA, **com_data),
        _fato("s", "20000.00", LUCROS, docs=(), cnpj=None, data="2026-04-10"),
    ]  # fmt: skip
    a = await _um(*duas)
    assert "ano: R$ 670.000,00" in a.explicacao
    assert (a.situacao, "dividendos, R$ 20.000,00 (" in a.explicacao) == ("pendente", True)
    # controles: as linhas da mesma leitura somam (do mesmo informe, ou da declaração)
    assert (await _um(_fato("a", "350000.00"), _fato("b", "340000.00"))).situacao == ATENCAO
    em_dois = _fato("a", "350000.00", docs=[(1, INFORME_PJ), (2, INFORME_PJ)])
    segunda_linha = _fato("b", "340000.00", docs=[(2, INFORME_PJ)])
    assert (await _um(em_dois, segunda_linha)).situacao == ATENCAO
    linhas = [_fato("a", "350000.00", docs=()), _fato("b", "340000.00", docs=())]
    assert "ano: R$ 690.000,00" in (await _um(*linhas)).explicacao
    # e as de empresas diferentes, cada uma com o seu informe
    outra = _fato("r", "340000.00", docs=[(2, INFORME_PJ)], cnpj=OMEGA)
    assert (await _um(_fato("i", "350000.00"), outra)).situacao == ATENCAO


async def test_rendas_que_so_podem_ser_diferentes_somam_e_a_sem_documento_e_cobrada() -> None:
    """Datas diferentes, ou linhas da mesma declaração, são rendas diferentes, com ou sem CNPJ."""
    marco = {"natureza": LUCROS, "docs": (), "data": "2026-03-10"}
    casos = [
        # a mesma empresa: um pagamento sem documento, e o de outro mês ou de outro dia com
        [_fato("a", "350000.00", **marco), _fato("b", "300000.00", LUCROS, data="2026-06-10")],
        [_fato("a", "350000.00", **marco), _fato("b", "300000.00", LUCROS, data="2026-03-20")],
        # o pagamento sem CNPJ não é o de outra data
        [
            _fato("a", "350000.00", cnpj=None, **marco),
            _fato("b", "300000.00", LUCROS, data="2026-06-10"),
        ],
        # duas linhas da declaração, uma com CNPJ (que tem informe) e a outra sem
        [
            _fato("d", "300000.00", docs=()),
            _fato("i", "300000.00"),
            _fato("a", "350000.00", docs=(), cnpj=None),
        ],
    ]
    for caso in casos:
        a = await _um(*caso)
        assert (a.situacao, "ano: R$ 650.000,00" in a.explicacao) == ("pendente", True), caso
        assert ", R$ 350.000,00 (" in a.explicacao, caso
    # nenhuma das duas linhas com documento: as duas são cobradas
    b = await _um(_fato("a", "350000.00", docs=()), _fato("b", "300000.00", docs=(), cnpj=None))
    assert f"rendimento tributável de PJ, R$ 650.000,00 ({INFORME_PJ})" in b.explicacao


async def test_total_anual_igual_aos_pagamentos_conta_o_lado_com_documento() -> None:
    # empate de valor: o suporte de um lado basta, e nada é cobrado (nem conforme o id)
    for a, d in (("a", "z"), ("z", "a")):
        for docs_anual, docs_pago in (((), [(2, INFORME_PJ)]), ([(2, INFORME_PJ)], ())):
            anual = _fato(a, "700000.00", LUCROS, docs=docs_anual)
            pago = _fato(d, "700000.00", LUCROS, docs=docs_pago, data="2026-03-10")
            assert (await _um(anual, pago)).situacao == ATENCAO


async def test_renda_sem_cnpj_pode_ser_a_das_empresas_conhecidas() -> None:
    # não se soma a elas: conta o maior dos dois lados
    informe = _fato("inf", "400000.00", LUCROS)
    for valor in ("400000.00", "300000.00"):
        a = await _um(informe, _fato("d", valor, LUCROS, cnpj=None, docs=()))
        assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_DUVIDA)
        assert "Soma dos rendimentos do ano: R$ 400.000,00" in a.explicacao
    # maior que tudo o que as empresas conhecidas pagaram: é ela que conta. Pode ser a do informe,
    # com outro valor: divergência, e não falta de documento
    b = await _um(informe, _fato("d", "700000.00", LUCROS, cnpj=None, docs=()))
    assert (b.situacao, "ano: R$ 700.000,00" in b.explicacao) == (ATENCAO, True)
    # com duas linhas para um informe, uma delas é outra renda: soma, e falta o documento dela
    linhas = [_fato(f"d{v}", f"{v}.00", LUCROS, cnpj=None, docs=()) for v in (400_000, 300_000)]
    e = await _um(informe, *linhas)
    assert (e.situacao, "dividendos, R$ 300.000,00 (" in e.explicacao) == ("pendente", True)
    # no exterior a fonte nunca tem CNPJ: extratos de valores diferentes são de bancos diferentes
    bancos = [_fato(c, v, EXTERIOR, cnpj=None, docs=[(n, EXTRATO_EXTERIOR)])
              for c, v, n in (("a", "400000.00", 1), ("b", "300000.00", 2))]  # fmt: skip
    assert (await _um(*bancos)).situacao == ATENCAO
    declarados = [_fato(c, v, EXTERIOR, cnpj=None, docs=())
                  for c, v in (("c", "400000.00"), ("d", "300000.00"))]  # fmt: skip
    c = await _um(*bancos, *declarados)
    assert (c.situacao, "ano: R$ 700.000,00" in c.explicacao) == (ATENCAO, True)
    # o banco declarado sem extrato é cobrado, e só ele
    d = await _um(bancos[0], *declarados)
    assert (d.situacao, "no exterior, R$ 300.000,00 (" in d.explicacao) == ("pendente", True)


async def test_declaradas_sem_cnpj_podem_repetir_empresas_diferentes() -> None:
    # segunda revisão do Coruja (#218): informes A e B, e as mesmas duas rendas declaradas sem
    # CNPJ nem documento. Uma pode repetir A e a outra, B: nada além de R$ 550 mil é certo
    informes = [
        _fato("a", "350000.00"),
        _fato("b", "200000.00", cnpj=OMEGA, docs=[(2, INFORME_PJ)]),
    ]
    declaradas = [
        _fato("x", "350000.00", cnpj=None, docs=()),
        _fato("y", "200000.00", cnpj=None, docs=()),
    ]
    a = await _um(*informes, *declaradas)
    assert (a.situacao, "ano: R$ 550.000,00" in a.explicacao) == ("inconclusivo", True)
    # com outra renda, passa do limite, e os informes que já existem não são cobrados
    b = await _um(*informes, *declaradas, _fato("j", "60000.00", "rendimento_exclusivo",
                                                docs=[(3, INFORME_FINANCEIRO)]))  # fmt: skip
    assert (b.situacao, "ano: R$ 610.000,00" in b.explicacao) == (ATENCAO, True)
    assert "Fora da soma, por não contar com certeza: R$ 550.000,00" in b.explicacao
    # controle: declaradas como de A, as duas são de A, e os R$ 200 mil dela não são os de B
    de_a = [_fato("x", "350000.00", docs=()), _fato("y", "200000.00", docs=())]
    c = await _um(*informes, *de_a)
    assert (c.situacao, "ano: R$ 750.000,00" in c.explicacao) == ("pendente", True)
    assert f"rendimento tributável de PJ, R$ 200.000,00 ({INFORME_PJ})" in c.explicacao


async def test_so_se_cobra_o_que_os_documentos_nao_comprovam() -> None:
    def falta(a: Achado) -> str | None:
        partes = a.explicacao.split("Falta documento de suporte de: ")
        return partes[1].split(".  ")[0].split(" (")[0] if len(partes) > 1 else None

    # o total do ano declarado, de R$ 700 mil, com comprovante de R$ 640 mil: faltam R$ 60 mil
    anual = _fato("anual", "700000.00", LUCROS, docs=())
    pagos = [_fato(f"p{n}", "320000.00", LUCROS, docs=[(n, INFORME_PJ)], data=f"2026-0{n}-10")
             for n in (3, 4)]  # fmt: skip
    assert falta(await _um(anual, *pagos)) == "lucros e dividendos, R$ 60.000,00"
    # uma linha só, sem CNPJ, com a renda de duas empresas que têm informe: nada falta
    a = _fato("a", "350000.00", LUCROS)
    b = _fato("b", "300000.00", LUCROS, cnpj=OMEGA, docs=[(2, INFORME_PJ)])
    assert falta(await _um(a, b, _fato("d", "650000.00", LUCROS, cnpj=None, docs=()))) is None
    # mas há mais linhas do que informes: a que sobra é cobrada
    linhas = [_fato(f"d{v}", f"{v}.00", LUCROS, cnpj=None, docs=())
              for v in (350_000, 300_000, 250_000)]  # fmt: skip
    assert falta(await _um(a, b, *linhas)) == "lucros e dividendos, R$ 250.000,00"
    # o arredondamento (até um centavo por valor somado) entre o total e os comprovantes não é falta
    for valor, esperado in (("640000.03", None), ("640000.04", "lucros e dividendos, R$ 0,04")):
        quase = _fato("anual", valor, LUCROS, docs=())
        assert falta(await _um(quase, *pagos)) == esperado
    # declarado x informe da mesma empresa: o documento existe, e a diferença é divergência (V08)
    juros = _fato("j", "300000.00", "rendimento_exclusivo", docs=[(3, INFORME_FINANCEIRO)])
    a_mais = _fato("d", "360000.00", LUCROS, docs=())
    assert falta(c := await _um(a, a_mais, juros)) is None
    assert (c.situacao, "ano: R$ 660.000,00" in c.explicacao) == (ATENCAO, True)
    # mas a segunda linha declarada da empresa, sem outro informe, é cobrada pelo valor dela,
    # mesmo com o informe em duas vias
    via = _fato("via", "350000.00", LUCROS, docs=[(4, INFORME_PJ)])
    linha, igual = (
        _fato(n, v, LUCROS, docs=()) for n, v in (("l", "200000.00"), ("g", a["valor"]))
    )
    for declarada in (a_mais, igual):
        c = await _um(a, via, declarada, linha, juros)
        assert falta(c) == "lucros e dividendos, R$ 200.000,00"
    # o informe do ano e os comprovantes dos mesmos pagamentos comprovam uma vez só
    recibos = [_fato(f"c{n}", v, LUCROS, docs=[(n, INFORME_PJ)], data=f"2026-0{n}-10")
               for n, v in ((5, "150000.00"), (6, "200000.00"))]  # fmt: skip
    assert (
        falta(await _um(a, *recibos, igual, linha, juros)) == "lucros e dividendos, R$ 200.000,00"
    )
    # duas linhas iguais e dois informes iguais da empresa: nada falta
    iguais = [_fato(n, "350000.00", LUCROS, docs=()) for n in ("i1", "i2")]
    assert falta(await _um(a, via, *iguais)) is None
    assert falta(await _um(a, *iguais)) == "lucros e dividendos, R$ 350.000,00"
    # a sobra dos informes de uma empresa (o retificado) não cobre o que falta de outra
    retificado = _fato("r", "340000.00", LUCROS, docs=[(4, INFORME_PJ)])
    de_outra = _fato("o", "300000.00", LUCROS, docs=(), cnpj=OMEGA)
    assert falta(await _um(a, retificado, de_outra)) == "lucros e dividendos, R$ 300.000,00"
    # o comprovante em duas vias comprova um pagamento só
    vias = [_fato(f"v{n}", "200000.00", LUCROS, docs=[(n, INFORME_PJ)], data="2026-03-10")
            for n in (5, 6)]  # fmt: skip
    abril = _fato("abr", "450000.00", LUCROS, docs=(), data="2026-04-10")
    assert falta(await _um(*vias, abril)) == "lucros e dividendos, R$ 450.000,00"
    # cada beneficiário tem a sua conta: o informe do titular não comprova a renda do dependente
    dep = _fato("dep", "350000.00", LUCROS, docs=(), pessoas=[DEPENDENTE])
    assert falta(await _um(a, dep)) == "lucros e dividendos, R$ 350.000,00"


async def test_a_diferenca_para_o_documento_nao_e_falta_mesmo_sem_cnpj() -> None:
    """Cada documento vale para uma linha, a de valor mais próximo. No exterior nunca há CNPJ, e o
    câmbio faz o declarado diferir do extrato que está no dossiê."""

    async def falta(*fatos: dict[str, Any]) -> list[str]:
        return re.findall(r", R\$ ([\d.]+,\d\d) \(TD-", (await _um(*fatos)).explicacao)

    sal = _fato("sal", "500000.00", cnpj=OMEGA, docs=[(2, INFORME_PJ)])
    declarado = _fato("d1", "133000.00", EXTERIOR, cnpj=None, docs=())
    outra = _fato("d2", "90000.00", EXTERIOR, cnpj=None, docs=())
    extrato, via, outro = (
        _fato(f"e{n}", v, EXTERIOR, cnpj=None, docs=[(n, EXTRATO_EXTERIOR)])
        for n, v in ((3, "130000.00"), (4, "130000.00"), (5, "88000.00"))
    )
    assert await falta(sal, declarado, extrato) == []
    assert await falta(sal, declarado, outra, extrato, outro) == []
    # a conta sem extrato é cobrada pelo valor dela, também com o extrato da outra em duas vias
    assert await falta(sal, declarado, outra, extrato) == ["90.000,00"]
    assert await falta(sal, declarado, outra, extrato, via) == ["90.000,00"]
    # o mesmo quando só um dos lados tem o CNPJ, e a empresa conhecida dos dois lados vem antes
    for da_linha, do_informe in ((None, BETA), (BETA, None)):
        linha = _fato("l", "350000.00", LUCROS, cnpj=da_linha, docs=())
        informe = _fato("i", "340000.00", LUCROS, cnpj=do_informe)
        assert await falta(sal, linha, informe) == []
    beta = _fato("b", "100000.00", LUCROS, docs=())
    sem_cnpj = _fato("s", "340000.00", LUCROS, cnpj=None, docs=())
    informes = [_fato("ib", "340000.00", LUCROS), _fato("is", "110000.00", LUCROS, cnpj=OMEGA,
                                                       docs=[(6, INFORME_PJ)])]  # fmt: skip
    assert await falta(sal, beta, sem_cnpj, *informes) == []


def _total_cobrado(a: Achado) -> Decimal:
    valores = re.findall(r", R\$ ([\d.]+,\d\d) \(TD-", a.explicacao)
    return sum((Decimal(v.replace(".", "").replace(",", ".")) for v in valores), Decimal(0))


type _Valor = tuple[int, str | None, str | None]  # milhares de reais, CNPJ, data (None: o ano)


async def _cobrado(natureza: str, documentos: list[_Valor], linhas: list[_Valor]) -> int:
    """Quantos milhares a V15 cobra pelas linhas declaradas, com esses documentos no dossiê."""
    fatos = [_fato("base", "900000.00")]  # outra renda, que já passa do limite e tem documento
    for n, (valor, cnpj, data) in enumerate([*documentos, *linhas]):
        docs = [(10 + n, INFORME_PJ)] if n < len(documentos) else ()
        fatos.append(_fato(f"f{n}", f"{valor}000.00", natureza, cnpj=cnpj, data=data, docs=docs))
    explicacao = (await _um(*fatos)).explicacao
    faltas = re.findall(r", R\$ ([\d.]+),00 \(TD-", explicacao)
    assert len(faltas) == ("Falta documento" in explicacao)
    return sum(int(v.replace(".", "")) for v in faltas) // 1000


@pytest.mark.parametrize(
    ("natureza", "documentos", "linhas", "falta"),
    [
        # os dois casos da #235: a segunda leitura de março não cobre abril (nem sem o CNPJ), e o
        # extrato de R$ 136 mil não reduz a conta de R$ 90 mil
        (LUCROS, [(350, BETA, MARCO), (340, BETA, MARCO)], [(300, BETA, ABRIL)], 300),
        (LUCROS, [(350, None, MARCO), (340, None, MARCO)], [(300, BETA, ABRIL)], 300),
        (EXTERIOR, [(136, None, None)], [(133, None, None), (90, None, None)], 90),
        # as sobras de vários extratos, juntas, também não cobrem a conta que não tem o seu
        (
            EXTERIOR,
            [(110, None, None), (210, None, None), (310, None, None)],
            [(100, None, None), (200, None, None), (300, None, None), (28, None, None)],
            28,
        ),
        # o caso do Coruja: a sobra do informe de A não reduz a outra linha de A
        (
            LUCROS,
            [(360, BETA, None), (200, OMEGA, None)],
            [(350, BETA, None), (200, BETA, None)],
            200,
        ),
        (
            LUCROS,
            [(136, None, None)],
            [(133, BETA, None), (90, OMEGA, None), (300, GAMA, None)],
            390,
        ),
        # o total do mês cobre os dias dele, e só eles
        (LUCROS, [(300, BETA, MES)], [(100, BETA, MARCO), (200, BETA, ABRIL)], 200),
        (LUCROS, [(100, BETA, MARCO), (200, BETA, MARCO_20)], [(300, BETA, MES)], 0),
        # revisão do Coruja no #246: o do dia e o do mês de março, juntos, não cobrem abril
        *(
            (natureza, [(350, do_dia, MARCO), (350, do_mes, MES)], [(300, da_linha, ABRIL)], 300)
            for natureza, do_dia, do_mes, da_linha in (
                (LUCROS, BETA, None, BETA),
                (LUCROS, BETA, BETA, BETA),
                (LUCROS, BETA, None, None),
                (EXTERIOR, None, None, None),
            )
        ),
        # o informe do ano já inclui o recibo de março: a sobra de R$ 10 mil não cobre abril
        *(
            (
                LUCROS,
                [(360, cnpj, None), (350, cnpj, MARCO)],
                [(350, da_linha, MARCO), (300, da_linha, ABRIL)],
                300,
            )
            for cnpj, da_linha in ((BETA, BETA), (BETA, None))
        ),
        (LUCROS, [(360, BETA, None), (350, BETA, MARCO)], [(300, BETA, ABRIL)], 300),
        (
            LUCROS,
            [(650, BETA, None), (350, BETA, MARCO)],
            [(350, BETA, MARCO), (300, BETA, ABRIL)],
            0,
        ),
        # com pagamentos iguais, o informe (ou o do mês) que é só o do recibo não cobre o outro
        *(
            (
                LUCROS,
                [(do_periodo, BETA, periodo), (350, BETA, MARCO)],
                [(350, BETA, MARCO), (350, BETA, outro)],
                falta,
            )
            for do_periodo, periodo, outro, falta in (
                (350, None, ABRIL, 350),
                (700, None, ABRIL, 0),
                (350, MES, MARCO_20, 350),
                (700, MES, MARCO_20, 0),
            )
        ),
        # mas o informe de outra empresa não inclui o recibo desta
        (
            LUCROS,
            [(300, OMEGA, None), (350, BETA, MARCO)],
            [(350, BETA, MARCO), (300, None, ABRIL)],
            0,
        ),
        # o total do ano e o pagamento datado são a mesma renda: falta, ou é comprovada, uma vez
        (LUCROS, [], [(200, BETA, None), (200, BETA, MARCO)], 200),
        (
            LUCROS,
            [(408, None, ABRIL)],
            [(400, BETA, None), (400, BETA, ABRIL), (300, OMEGA, None)],
            300,
        ),
        (LUCROS, [(350, BETA, MES), (350, BETA, MARCO)], [(650, BETA, None)], 300),
        # para saber de quem é cada linha, o total do mês e o pagamento do dia contam os dois: juntos
        # são o informe da OMEGA, e só a da BETA fica sem documento
        (
            LUCROS,
            [(500, OMEGA, None)],
            [(150, BETA, MARCO), (400, None, MES), (100, None, MARCO)],
            150,
        ),
        # o total do ano sem CNPJ é da empresa do informe, e não da que só tem pagamentos datados
        (
            LUCROS,
            [(493, OMEGA, None)],
            [(498, None, None), (100, BETA, MARCO), (233, BETA, ABRIL)],
            333,
        ),
        # o recibo de abril sem CNPJ é da empresa que tem os outros recibos parecidos com as linhas
        (
            LUCROS,
            [(91, BETA, MARCO), (208, None, ABRIL)],
            [(120, None, MARCO), (90, BETA, MARCO), (210, BETA, ABRIL)],
            120,
        ),
        # mesmo que outro recibo dela tenha valor bem diferente do declarado
        (
            LUCROS,
            [(82, None, MARCO), (90, BETA, ABRIL)],
            [(80, BETA, MARCO), (150, None, ABRIL), (120, BETA, ABRIL)],
            150,
        ),
        # o informe e os recibos são a mesma renda: não se somam. Os recibos valem no lugar do
        # informe que é menor do que eles, e não do que é igual
        (
            LUCROS,
            [(300, BETA, None), (350, BETA, MARCO)],
            [(300, BETA, None), (100, BETA, None), (200, BETA, None)],
            250,
        ),
        (
            LUCROS,
            [(300, BETA, None), (350, BETA, MARCO), (350, None, ABRIL)],
            [(100, None, None), (600, None, None)],
            0,
        ),
        (
            LUCROS,
            [(350, BETA, None), (350, BETA, MARCO)],
            [(200, BETA, None), (300, BETA, None)],
            200,
        ),
        # ou só o que passam dele comprova outra linha
        (
            LUCROS,
            [(290, BETA, None), (350, BETA, MARCO)],
            [(310, BETA, None), (50, BETA, None)],
            0,
        ),
        # o que os recibos não comprovam do mês continua em linhas: o resto do informe é de uma
        (
            LUCROS,
            [(50, BETA, MARCO), (350, BETA, None)],
            [(300, BETA, MES), (100, BETA, MES), (50, BETA, MES)],
            100,
        ),
        # e o da empresa sem informe se junta aos informes da outra
        (
            LUCROS,
            [(350, BETA, None), (350, BETA, None), (100, OMEGA, MARCO)],
            [(350, None, None), (350, None, None), (100, None, None)],
            0,
        ),
    ],
)
async def test_a_sobra_do_comprovante_fica_na_sua_linha_e_na_sua_data(
    natureza: str, documentos: list[_Valor], linhas: list[_Valor], falta: int
) -> None:
    assert await _cobrado(natureza, documentos, linhas) == falta


@pytest.mark.parametrize(
    ("documentos", "linhas", "falta"),
    [
        # o informe e o retificado são um informe só: para os pagamentos datados e para outra linha
        (
            [(350, BETA, None), (340, BETA, None)],
            [(350, BETA, MARCO), (300, BETA, ABRIL)],
            300,
        ),
        ([(350, BETA, None), (340, BETA, None)], [(350, BETA, None), (200, BETA, None)], 200),
        # a leitura repetida não comprova linhas que por acaso somam o valor dela
        (
            [(350, BETA, None)] * 2,
            [(200, BETA, None), (150, BETA, None), (200, BETA, None), (150, BETA, None)],
            350,
        ),
        # nem a única linha parecida, se o informe é o total de outras duas
        (
            [(500, BETA, None)] * 2,
            [(400, BETA, None), (100, BETA, None), (450, BETA, None)],
            450,
        ),
        # a segunda via do informe do ano é o mesmo total: não comprova o que os recibos já
        # tiraram dele, nem um pagamento a mais
        (
            [(350, BETA, MARCO), *[(350, BETA, None)] * 2],
            [(350, BETA, MARCO), (350, BETA, ABRIL)],
            350,
        ),
        (
            [(350, BETA, MARCO), *[(350, BETA, None)] * 2],
            [(350, BETA, MARCO), (200, BETA, ABRIL), (150, BETA, MAIO)],
            350,
        ),
        (
            [(350, BETA, MARCO), (350, BETA, None), (340, BETA, None)],
            [(350, BETA, MARCO), (350, BETA, ABRIL)],
            350,
        ),
        (
            [(350, BETA, MARCO), *[(350, BETA, None)] * 2],
            [(350, None, MARCO), (350, None, ABRIL)],
            350,
        ),
        (
            [(350, BETA, MARCO), *[(350, BETA, MES)] * 2],
            [(350, BETA, MARCO), (350, BETA, MARCO_20)],
            350,
        ),
        (
            [(350, BETA, MARCO), *[(700, BETA, None)] * 2],
            [(350, BETA, MARCO), (350, BETA, ABRIL), (350, BETA, MAIO)],
            350,
        ),
        ([(350, BETA, None)] * 2, [(350, BETA, MARCO), (350, BETA, ABRIL)], 350),
        # dois recibos iguais do mesmo dia, de dois pagamentos: o informe já inclui os dois
        (
            [*[(400, BETA, MARCO)] * 2, (800, BETA, None)],
            [*[(400, BETA, MARCO)] * 2, (300, BETA, ABRIL)],
            300,
        ),
        # o recibo lido duas vezes, com até 10% de diferença, comprova um pagamento do total do ano
        ([(100, BETA, MARCO), (90, BETA, MARCO)], [(190, BETA, None)], 90),
        # controles: com mais diferença, dois recibos do mesmo dia são dois pagamentos; duas linhas
        # parecidas, com dois informes parecidos, são duas rendas; e documentos parecidos de duas
        # empresas, ou sem o CNPJ, não são o mesmo
        ([(100, BETA, MARCO), (85, BETA, MARCO)], [(185, BETA, None)], 0),
        ([(350, BETA, None), (340, BETA, None)], [(360, BETA, None), (345, BETA, None)], 0),
        ([(350, BETA, None)] * 2, [(350, BETA, None)] * 2, 0),
        (
            [(350, BETA, None), (340, BETA, None)],
            [(200, BETA, None), (150, BETA, None), (200, BETA, None), (140, BETA, None)],
            0,
        ),
        (
            [(350, BETA, MARCO), *[(700, BETA, None)] * 2],
            [(350, BETA, MARCO), (350, BETA, ABRIL)],
            0,
        ),
        # o documento sem o CNPJ pode ser o da outra renda: não é segunda via, nem o informe que já
        # inclui o recibo
        ([(350, BETA, None), (350, None, None)], [(350, BETA, None), (300, BETA, None)], 0),
        (
            [(350, BETA, MARCO), (350, None, None)],
            [(350, BETA, MARCO), (300, BETA, ABRIL)],
            0,
        ),
        (
            [(350, BETA, None), (340, OMEGA, None)],
            [(350, BETA, None), (200, OMEGA, None), (140, OMEGA, None)],
            0,
        ),
        (
            [(350, None, None), (340, None, None)],
            [(350, BETA, None), (200, OMEGA, None), (140, OMEGA, None)],
            0,
        ),
    ],
)
async def test_leituras_do_mesmo_comprovante_contam_uma_vez(
    documentos: list[_Valor], linhas: list[_Valor], falta: int
) -> None:
    assert await _cobrado(LUCROS, documentos, linhas) == falta


@pytest.mark.parametrize(
    ("extratos", "contas", "falta"),
    [
        ([(250, None)] * 2, [(250, None)] * 2, 0),
        ([(100, None)] * 12, [(100, None)] * 12, 0),
        # três contas parecidas e dois extratos: falta o da mais distante deles
        ([(95, None)] * 2, [(100, None), (96, None), (92, None)], 100),
        # sem outra conta parecida, da mesma data, é o mesmo extrato lido duas vezes
        ([(350, None), (200, None), (200, None)],
         [(350, None), (200, None), (100, None), (100, None)], 200),
        ([(250, None)] * 2, [(250, MARCO), (250, ABRIL)], 250),
    ],
)  # fmt: skip
async def test_extratos_de_mesmo_valor_podem_ser_de_contas_diferentes(
    extratos: list[tuple[int, str | None]], contas: list[tuple[int, str | None]], falta: int
) -> None:
    documentos, linhas = ([(valor, None, data) for valor, data in xs] for xs in (extratos, contas))
    assert await _cobrado(EXTERIOR, documentos, linhas) == falta


async def test_centavos_de_arredondamento_nao_separam_o_informe_das_linhas_dele() -> None:
    # dois informes parecidos da mesma empresa: o segundo é o de três linhas, que somam um centavo
    # a mais
    linhas = [_fato(f"c{n}", valor, LUCROS, docs=())
              for n, valor in enumerate(["380000.00", *["116666.67"] * 3])]  # fmt: skip
    informes = [_fato(f"e{n}", valor, LUCROS, docs=[(n, INFORME_PJ)])
                for n, valor in enumerate(["380000.00", "350000.00"])]  # fmt: skip
    assert _total_cobrado(await _um(*linhas, *informes)) == 0


@pytest.mark.parametrize(
    ("documentos", "linhas", "falta"),
    [
        # um informe pode ser o total de várias linhas da empresa, mesmo com valor divergente
        ([(400, BETA, None)], [(100, BETA, None), (300, BETA, None)], 0),
        ([(399, BETA, None)], [(100, BETA, None), (300, BETA, None)], 0),
        ([(350, BETA, None)], [(200, BETA, None), (150, None, None)], 0),
        # também quando cada empresa declara as suas com diferença, tenha o informe o CNPJ ou não
        *(
            (
                [(490, da_beta, None), (205, da_omega, None)],
                [(200, BETA, None), (300, BETA, None), (200, OMEGA, None), (5, OMEGA, None)],
                0,
            )
            for da_beta, da_omega in ((BETA, OMEGA), (None, None), (BETA, None))
        ),
        # uma linha sem CNPJ pode ser o total de duas empresas, uma com o informe e outra com recibos
        ([(350, BETA, None), (105, OMEGA, MARCO), (315, None, ABRIL)], [(770, None, None)], 0),
        # e a linha que não cabe nele é cobrada inteira
        ([(401, BETA, None)], [(100, BETA, None), (300, BETA, None), (90, BETA, None)], 90),
        ([(401, None, None)], [(100, BETA, None), (300, BETA, None), (90, BETA, None)], 90),
        ([(133, BETA, None)], [(50, BETA, None), (83, BETA, None), (90, BETA, None)], 90),
        ([(400, BETA, None)], [(380, BETA, None), (150, BETA, None), (250, BETA, None)], 380),
        # também a maior do que ele, de qualquer empresa
        ([(400, BETA, None)], [(410, BETA, None), (150, BETA, None), (250, BETA, None)], 410),
        ([(400, None, None)], [(410, BETA, None), (150, BETA, None), (250, BETA, None)], 410),
        ([(400, None, None)], [(410, BETA, None), (150, OMEGA, None), (250, OMEGA, None)], 410),
        # tão perto de uma linha quanto da soma das outras duas: cobra o menor valor
        ([(110, BETA, None)], [(100, BETA, None), (60, BETA, None), (60, BETA, None)], 100),
        # o do ano também pode ser o total de linhas anuais e de pagamentos datados
        ([(400, BETA, None)], [(100, BETA, None), (120, BETA, MARCO), (180, BETA, ABRIL)], 0),
        # com o informe antigo e o recibo de tudo, por valor nada falta, e nada se cobra
        (
            [(108, BETA, None), (120, BETA, MARCO), (150, OMEGA, None)],
            [(66, BETA, None), (36, BETA, None), (18, BETA, None), (150, OMEGA, None)],
            0,
        ),
        # três informes, cada um com o total de duas linhas, algumas quase iguais a outro informe
        (
            [(100, None, None), (88, None, None), (70, None, None)],
            [(v, None, None) for v in (76, 24, 61, 27, 35, 35)],
            0,
        ),
        # o informe sem CNPJ é de uma empresa só: a de valor mais próximo, em qualquer data
        ([(700, None, None)], [(350, BETA, MARCO), (300, OMEGA, ABRIL)], 300),
        (
            [(350, None, None)],
            [(100, BETA, None), (100, OMEGA, MARCO), (250, OMEGA, ABRIL)],
            100,
        ),
        # e os informes sem CNPJ, juntos, não comprovam mais do que o valor deles, ou do que as
        # linhas mais próximas dele, das empresas em que falta documento
        (
            [(433, None, MARCO), (48, None, ABRIL)],
            [(113, BETA, None), (433, OMEGA, MARCO), (48, OMEGA, ABRIL)],
            113,
        ),
        ([(174, None, None)], [(174, BETA, None), (166, OMEGA, MARCO), (250, OMEGA, ABRIL)], 416),
        (
            [(300, None, None), (36, GAMA, None)],
            [
                *((100, BETA, None), (204, BETA, None), (36, GAMA, None)),
                *((166, OMEGA, MARCO), (250, OMEGA, ABRIL)),
            ],
            416,
        ),
        # a linha que já tem o seu documento não paga a diferença entre as outras e o informe delas
        (
            [(530, BETA, None), (286, None, None), (5, GAMA, None)],
            [(528, BETA, None), (234, None, None), (58, None, None), (5, GAMA, None)],
            0,
        ),
        # as linhas que já têm par contam: o informe de R$ 42 mil é de duas, e nada falta
        (
            [(350, None, MARCO), (50, None, MARCO_20), (42, OMEGA, None), (8, GAMA, None)],
            [(400, BETA, None), (40, None, None), (2, None, None), (8, GAMA, MARCO_20)],
            0,
        ),
        # o recibo sem CNPJ mais perto do pagamento de uma empresa pode ser do total anual da outra
        (
            [(150, None, None), (50, None, MARCO), (150, BETA, ABRIL)],
            [(110, BETA, None), (90, BETA, None), (40, OMEGA, MARCO), (110, OMEGA, ABRIL)],
            0,
        ),
        # com o CNPJ dos dois lados, o informe é daquela linha, mesmo com valor divergente
        (
            [(297, BETA, None), (245, GAMA, None)],
            [(300, BETA, None), (250, None, None), (120, OMEGA, None)],
            120,
        ),
        # o informe de R$ 76 mil comprova a linha de R$ 50 mil, e não a de R$ 400 mil
        (
            [(81, None, None), (76, None, None)],
            [(400, None, None), (80, BETA, None), (50, OMEGA, None)],
            400,
        ),
        # e o de R$ 110 mil, a linha de R$ 100 mil: deixa menos renda sem documento
        (
            [(110, None, None)],
            [(100, BETA, None), (40, BETA, None), (40, BETA, None), (90, OMEGA, None)],
            170,
        ),
        # também quando só o informe tem o CNPJ, e quando ninguém tem
        ([(153, BETA, None)], [(120, None, None), (105, None, None), (45, None, None)], 120),
        (
            [(400, None, None), (395, None, None)],
            [(400, None, None), (150, None, None), (250, None, None)],
            0,
        ),
        # a linha sem CNPJ não comprova nada, e a sobra do informe de uma empresa não cobre outra
        ([(400, GAMA, None)], [(300, BETA, None), (100, None, MARCO)], 300),
        # doze linhas e um informe ainda se comparam
        ([(60, BETA, None)], [(50, BETA, None), *[(100, BETA, None)] * 11], 1100),
    ],
)
async def test_o_informe_pode_ser_o_total_de_varias_linhas_de_uma_empresa(
    documentos: list[_Valor], linhas: list[_Valor], falta: int
) -> None:
    assert await _cobrado(LUCROS, documentos, linhas) == falta


def _linhas(cnpj: str | None, *valores: int) -> list[_Valor]:
    return [(valor, cnpj, None) for valor in valores]


@pytest.mark.parametrize("limite", [MAX_DIVISOES, 0])  # 0: sempre a conta de divisões demais
@pytest.mark.parametrize(
    ("documentos", "linhas", "falta"),
    [
        # revisão do Coruja no #246: o informe de uma empresa não comprova a renda de outra
        (_linhas(OMEGA, 770), _linhas(BETA, *range(20, 121, 10)), 770),
        (_linhas(OMEGA, 770), _linhas(BETA, *range(20, 111, 10)), 650),
        (
            _linhas(BETA, 50, 100) + _linhas(OMEGA, 900),
            _linhas(BETA, *range(20, 131, 10)) + _linhas(OMEGA, 10),
            750,
        ),
        # e o informe sem CNPJ é de uma só, por maior que seja: a outra fica sem documento
        (_linhas(None, 1400), _linhas(BETA, *range(25, 116, 10)) + _linhas(OMEGA, 700), 700),
        (
            _linhas(None, 700, 700),
            _linhas(BETA, *range(25, 116, 10)) + _linhas(OMEGA, 300) + _linhas(GAMA, 300),
            300,
        ),
        # nem comprova mais do que o valor dele
        (_linhas(None, 95), _linhas(BETA, *range(25, 116, 10)) + _linhas(OMEGA, 300), 905),
        (
            _linhas(None, 1400, 45),
            _linhas(BETA, *range(25, 116, 10)) + _linhas(OMEGA, 300, 400),
            655,
        ),
        # se o informe da linha tem o CNPJ, é dela; o sem CNPJ fica para a outra empresa
        (_linhas(BETA, 160) + _linhas(None, 60), _linhas(BETA, 100) + _linhas(OMEGA, 200), 0),
        # a segunda via continua a ser o mesmo informe
        (_linhas(BETA, 600, 600), _linhas(BETA, *[100] * 12), 600),
        (_linhas(BETA, 500, 500), _linhas(BETA, 900, 500), 900),
        # e o informe parecido com o de outra linha continua a ser o de várias
        (_linhas(BETA, 500, 490), _linhas(BETA, 490, 300, 200), 0),
        (_linhas(BETA, 500, 455, 454), _linhas(BETA, 441, 440), 0),
        # mas dois informes iguais, com uma linha para cada um, são duas rendas
        (
            _linhas(OMEGA, 200, 200) + _linhas(None, 200),
            _linhas(BETA, 200) + _linhas(None, 200, 200),
            0,
        ),
        # assim como dois recibos iguais de datas diferentes, e o de março não é o de abril
        ([(350, BETA, MARCO), (350, BETA, ABRIL)], _linhas(BETA, 700), 0),
        ([(340, BETA, MARCO)], [(350, BETA, ABRIL)], 350),
        # as linhas sem CNPJ também contam: pelos documentos que podem ser delas
        (_linhas(None, *[100] * 11), _linhas(None, *[100] * 11, 300), 300),
        (
            _linhas(OMEGA, *range(100, 110), 900),
            _linhas(None, *range(100, 111)) + _linhas(BETA, 700),
            700,
        ),
        # e a diferença de cada linha para o documento dela é divergência, e não falta
        (
            _linhas(BETA, *range(98, 220, 10)) + _linhas(None, 280),
            _linhas(BETA, *range(100, 222, 10)) + _linhas(OMEGA, 300),
            0,
        ),
    ],
)
async def test_com_divisoes_demais_cada_empresa_se_confere_sozinha(
    monkeypatch: pytest.MonkeyPatch,
    limite: int,
    documentos: list[_Valor],
    linhas: list[_Valor],
    falta: int,
) -> None:
    monkeypatch.setattr("irpf_ai.checks.verificador.regras.v15.MAX_DIVISOES", limite)
    assert await _cobrado(LUCROS, documentos, linhas) == falta


@pytest.mark.parametrize(
    ("informes", "linhas", "falta"),
    [
        # a sobra do informe não reduz a outra linha, e a diferença para as duas é só divergência
        ((360,), (350, 200), 200),
        ((900,), (500, 500), 0),
        # nem o informe que o retificado substitui
        ((500, 490), (490, 200), 200),
    ],
)
async def test_a_empresa_de_poucas_linhas_nao_perde_a_conta_exata(
    informes: tuple[int, ...], linhas: tuple[int, ...], falta: int
) -> None:
    # só as linhas da BETA passam do limite: faltam R$ 750 mil
    documentos = _linhas(BETA, 50, 100) + _linhas(OMEGA, *informes)
    declarado = _linhas(BETA, *range(20, 131, 10)) + _linhas(OMEGA, *linhas)
    assert await _cobrado(LUCROS, documentos, declarado) == 750 + falta


@pytest.mark.parametrize(
    ("informes", "linhas", "falta"),
    [
        # revisão do Coruja no #246: o informe e o retificado são parecidos com uma linha só, e
        # nenhum dos dois comprova a outra renda
        (_linhas(BETA, 500, 490), _linhas(BETA, 490, 200), 200),
        (_linhas(BETA, 500, 490), _linhas(None, 490, 200), 200),
        (_linhas(BETA, 500, 490), _linhas(BETA, 490) + _linhas(None, 200), 200),
        (_linhas(BETA, 500, 490), _linhas(None, 490) + _linhas(BETA, 200), 200),
        (_linhas(BETA, 500, 490, 480), _linhas(BETA, 490, 200, 150), 350),
        (_linhas(BETA, 500, 490, 490), _linhas(BETA, 490, 490, 200), 200),
        # também se a linha só é parecida com o retificado, ou se é a do informe de outra empresa
        (_linhas(BETA, 500, 455), _linhas(BETA, 440, 200), 200),
        (_linhas(BETA, 450, 450) + _linhas(OMEGA, 450), _linhas(None, 450, 450, 300), 300),
        # controles: há para cada informe uma linha parecida, ou várias que somam um valor parecido
        (_linhas(BETA, 500, 455), _linhas(BETA, 545, 460), 0),
        (_linhas(BETA, 505, 488), _linhas(BETA, 490, 300, 200), 0),
        (_linhas(BETA, 500, 490, 490), _linhas(BETA, 490, 490, 300, 200), 0),
        # e o informe de outra empresa, que é o de duas linhas, não toma a da segunda leitura
        (_linhas(BETA, 450, 450) + _linhas(OMEGA, 600), _linhas(None, 450, 450, 350, 250), 0),
    ],
)
async def test_o_retificado_nao_libera_o_original_para_outra_renda(
    informes: list[_Valor], linhas: list[_Valor], falta: int
) -> None:
    for documentos, declarado in product((informes, informes[::-1]), (linhas, linhas[::-1])):
        assert await _cobrado(LUCROS, documentos, declarado) == falta


def _em_abril(cnpj: str | None, *valores: int) -> list[_Valor]:
    return [(valor, cnpj, f"2026-04-{dia:02}") for dia, valor in enumerate(valores, start=1)]


def _em_marco(cnpj: str | None, *valores: int) -> list[_Valor]:
    return [(valor, cnpj, MARCO) for valor in valores]


_MARCO_E_ABRIL = [(350, BETA, MARCO), *_em_abril(BETA, *[35] * 9)]


# revisão do Coruja no #246, na #262: com onze linhas e dois informes, a OMEGA sozinha já dá divisões
# demais para comparar, e nada dela fica sem documento. A conta das outras tem de ser a que elas
# teriam sem ela, com linhas grandes ou pequenas
_EM_DIA: tuple[tuple[list[_Valor], list[_Valor]], ...] = (
    ([], []),
    (_linhas(OMEGA, 500, 600), _linhas(OMEGA, *[100] * 11)),
    (_linhas(OMEGA, 25, 30), _linhas(OMEGA, *[5] * 11)),
)


@pytest.mark.parametrize(
    ("documentos", "linhas", "falta"),
    [
        # as linhas da BETA valem o que foi declarado, e não o que o documento delas comprova
        (_linhas(BETA, 400), _linhas(BETA, 410, 250, 150), 410),
        (_linhas(BETA, 500, 490), _linhas(BETA, 500, 300, 190), 0),
        # o documento sem CNPJ é do mês dele: o de março não comprova o de abril
        (
            [(350, BETA, MARCO), (350, None, MES)],
            _em_abril(BETA, *[35] * 9),
            315,
        ),
        ([(350, None, MES)], [(350, BETA, MARCO), *_em_abril(BETA, *[35] * 9)], 315),
        # e é inteiro da linha que comprova, mesmo de outro valor: a OMEGA, em dia, não precisa dele
        (_linhas(None, 100), _linhas(BETA, 160), 0),
        (_linhas(None, 100), _linhas(BETA, 110, 50), 50),
        (_linhas(None, 100), _linhas(BETA, 110, 110), 110),
        # a linha sem CNPJ também: a sobra do informe da BETA não a comprova
        (_linhas(BETA, 500), _linhas(BETA, 410) + _linhas(None, 250), 250),
        # controles: nada falta
        (_linhas(BETA, 800), _linhas(BETA, 410, 250, 150), 0),
        (_linhas(BETA, 800), _linhas(BETA, 410, 250) + _linhas(None, 150), 0),
        ([(315, None, "2026-04")], _em_abril(BETA, *[35] * 9), 0),
        (
            [(350, None, MES), (315, BETA, "2026-04")],
            [(350, BETA, MARCO), *_em_abril(BETA, *[35] * 9)],
            0,
        ),
        (_linhas(BETA, 400) + _linhas(None, 410), _linhas(BETA, 410, 250, 150), 0),
        (_linhas(None, 140, 130), _linhas(BETA, 150, 140), 0),  # a diferença é divergência
        # a BETA, em dia e de poucas linhas, fica: o documento de 460 pode ser dela, com 350 e 100
        (
            _linhas(GAMA, 340, 100) + _linhas(BETA, 350) + _linhas(None, 460),
            _linhas(BETA, 350) + _linhas(None, 450, 50, 100, 350),
            0,
        ),
        # revisão do Coruja no #311: o comprovante de abril não é a cópia do de março, que comprova
        # as linhas de 300 e 190, seja o valor dele igual ou não
        (
            [*_em_marco(BETA, 500, 490), (490, BETA, ABRIL)],
            [*_em_marco(BETA, 500, 300, 190), (490, BETA, ABRIL)],
            0,
        ),
        (
            [*_em_marco(BETA, 500, 490), (491, BETA, ABRIL)],
            [*_em_marco(BETA, 500, 300, 190), (491, BETA, ABRIL)],
            0,
        ),
        (_em_marco(BETA, 500, 490, 490), _em_marco(BETA, 500, 300, 190), 0),  # a da mesma data é
        # e dois comprovantes de março, sem CNPJ, não comprovam abril nem abatem a mesma linha
        (_em_marco(None, 350, 300), _MARCO_E_ABRIL, 315),
        (_em_marco(None, 350, 400), _MARCO_E_ABRIL, 315),
        ([(350, None, MES), (300, None, MARCO)], _MARCO_E_ABRIL, 315),
        (_em_marco(None, 350, 340, 300), _MARCO_E_ABRIL, 315),
        # controles: o de abril comprova o que é do período dele
        ([(350, None, MARCO), (315, None, "2026-04")], _MARCO_E_ABRIL, 0),
        ([(350, None, MARCO), (35, None, "2026-04-02")], _MARCO_E_ABRIL, 280),
        (
            [(350, None, MARCO), (35, None, "2026-04-02"), (35, None, "2026-04-03")],
            _MARCO_E_ABRIL,
            245,
        ),
    ],
)
async def test_a_empresa_de_linhas_demais_nao_muda_a_conta_de_outra(
    documentos: list[_Valor], linhas: list[_Valor], falta: int
) -> None:
    for da_omega, dela in _EM_DIA:
        docs, declarado = [*documentos, *da_omega], [*linhas, *dela]
        for ordem in product((docs, docs[::-1]), (declarado, declarado[::-1])):
            assert await _cobrado(LUCROS, *ordem) == falta


@pytest.mark.parametrize(
    ("informe", "falta"),
    # com sobra para a metade da linha ou mais, ela pode ser da OMEGA, como na conta exata
    [(700, 0), (650, 0), (640, 100), (600, 100)],
)
async def test_a_linha_sem_cnpj_pode_ser_da_empresa_de_linhas_demais_que_tem_sobra(
    informe: int, falta: int
) -> None:
    linhas = _linhas(OMEGA, *[100] * 11) + _linhas(None, 100)
    assert await _cobrado(LUCROS, _linhas(OMEGA, 500, informe), linhas) == falta


# a OMEGA em dia, com seis linhas de 100: os documentos dela e as datas das linhas
_MESES = [f"2026-{mes:02}-10" for mes in range(1, 7)]
_ANO: list[str | None] = [None] * 6
_OMEGAS: dict[str, tuple[list[_Valor], Sequence[str | None]]] = {
    "dois informes": (_linhas(OMEGA, 200, 400), _ANO),
    "dois informes, com sobra": (_linhas(OMEGA, 200, 500), _ANO),
    "um informe e pagamentos datados": (_linhas(OMEGA, 600), _MESES),
    "dois informes e pagamentos datados": (_linhas(OMEGA, 200, 400), _MESES),
    "recibos do dia": ([(100, OMEGA, dia) for dia in _MESES], _MESES),
    "recibos do mês": ([(100, OMEGA, dia[:7]) for dia in _MESES], _MESES),
    "recibos com sobra": ([(150, OMEGA, dia) for dia in _MESES], _MESES),
    "informe e recibos de alguns meses": (
        [(700, OMEGA, None), *[(100, OMEGA, dia) for dia in _MESES[3:]]],
        _MESES,
    ),
}


@pytest.mark.parametrize(
    ("documentos", "linhas"),
    [
        ([], _linhas(None, 100)),
        ([], _linhas(None, 100, 900)),
        ([], _linhas(None, 1500)),
        ([], [(100, None, MARCO)]),
        ([], [(100, None, MARCO_20)]),
        ([], [(100, None, MES), (250, None, "2026-12-10")]),
        ([], [(100, None, MARCO), (100, None, MAIO)]),
        ([(100, None, MARCO)], [(100, None, MAIO)]),
        (_linhas(None, 100), _linhas(BETA, 160) + _linhas(None, 100)),
    ],
)
@pytest.mark.parametrize("omega", _OMEGAS)
async def test_a_empresa_em_dia_conta_como_na_conta_exata(
    monkeypatch: pytest.MonkeyPatch,
    omega: str,
    documentos: list[_Valor],
    linhas: list[_Valor],
) -> None:
    dela, datas = _OMEGAS[omega]
    docs = [*documentos, *dela]
    declarado = [*linhas, *[(100, OMEGA, data) for data in datas]]
    faltas = []
    for limite in (10**9, 2000):  # sem limite, e com divisões demais por causa da OMEGA
        monkeypatch.setattr(v15, "MAX_DIVISOES", limite)
        faltas.append(
            [
                await _cobrado(LUCROS, *ordem)
                for ordem in ((docs, declarado), (docs[::-1], declarado[::-1]))
            ]
        )
    assert faltas[0] == faltas[1]


@pytest.mark.parametrize(
    ("documentos", "linhas", "falta"),
    [
        # sem linha sem CNPJ, só vale a conta de cada empresa: a de todas juntas, pelo valor, cobraria
        (
            [(550, BETA, None), (100, None, FEVEREIRO)],
            [*_linhas(BETA, 100, 300, 300), (100, BETA, "2026-04")],
            0,
        ),
        # o documento sem CNPJ não é o de uma linha que já tem o dela, da empresa em dia
        (
            [(100, BETA, FEVEREIRO), (100, None, None), (200, None, "2026-04")],
            [(100, BETA, None), (200, OMEGA, MES), (300, None, None)],
            0,
        ),
        # a segunda leitura do informe não deixa sobra para a linha sem CNPJ
        (
            _linhas(BETA, 350, 350),
            [*_linhas(BETA, 100, 100, 200), (100, BETA, MES), (100, None, None)],
            100,
        ),
        # o documento do mês do fato sem CNPJ, que pode ser o dele
        (
            [(100, BETA, FEVEREIRO), (300, BETA, MES)],
            [*_linhas(BETA, 100, 100, 100), (100, None, "2026-02-10")],
            0,
        ),
        # com os totais, a empresa deixaria de estar em dia: fica inteira
        (_linhas(BETA, 100, 100, 220), [*_linhas(BETA, *[100] * 4), (100, None, MES)], 0),
        # com menos fatos, ou fica como está
        (
            [(100, BETA, FEVEREIRO), (100, BETA, FEVEREIRO), (200, BETA, MES), (400, BETA, MES)],
            [(100, BETA, None), (200, BETA, MARCO), (300, BETA, MARCO), (200, None, MARCO)],
            0,
        ),
        (
            [(200, BETA, None), (100, BETA, FEVEREIRO)],
            [*_linhas(BETA, 100, 100), (100, BETA, MES), (100, None, "2026-04")],
            100,
        ),
        # o recibo já está no informe do mês, e o pagamento do dia, no total declarado do mês
        (
            [(300, BETA, MES), (100, BETA, MARCO)],
            _linhas(BETA, 100, 100) + _linhas(None, 100, 100),
            100,
        ),
        (
            [(600, BETA, None), (100, None, "2026-04")],
            [(100, BETA, MES), (200, BETA, MES), (300, BETA, MARCO), (100, None, FEVEREIRO)],
            0,
        ),
        # uma linha para cada documento, do maior ao menor; o que passa deles é diferença
        (
            [(100, BETA, MARCO), (320, BETA, MARCO)],
            [(100, BETA, None), (100, BETA, MARCO), (200, BETA, MARCO), (200, None, MARCO)],
            0,
        ),
        (
            [(100, BETA, None), (100, None, FEVEREIRO)],
            [(100, BETA, MES), (300, BETA, MARCO), *_linhas(None, 100, 100)],
            0,
        ),
        # a data mais precisa do grupo, e só os períodos em que há algum fato
        (
            [(100, BETA, MES), (100, BETA, MARCO), (100, None, "2026-05")],
            [(100, OMEGA, MARCO_20), (100, None, None), (100, None, "2026-04")],
            200,
        ),
        (
            [(100, BETA, FEVEREIRO), (100, BETA, MARCO)],
            [
                (100, BETA, None),
                (100, BETA, MARCO),
                (100, OMEGA, FEVEREIRO),
                (100, None, None),
                (100, None, MARCO_20),
            ],
            200,
        ),
        # sem linha sem CNPJ, a empresa em dia sai: o documento sem CNPJ não precisa ser dela
        (
            [(100, BETA, MES), (100, None, None), (100, None, FEVEREIRO)],
            [(100, BETA, None), *_linhas(OMEGA, 100, 100), (400, OMEGA, "2026-01")],
            0,
        ),
        # a cópia do informe não comprova nada, nem muda a conta que se faz
        (
            [(250, BETA, None), (250, BETA, None)],
            [*_linhas(BETA, 100, 100, 100, 100), (100, None, None)],
            200,
        ),
        (
            [(700, BETA, None), (700, BETA, None)],
            [
                *_linhas(BETA, 100, 100),
                (300, BETA, "2026-01"),
                (100, BETA, "2026-04"),
                (450, None, FEVEREIRO),
            ],
            100,
        ),
        # nem a segunda leitura, de outro valor, vira sobra da empresa em dia
        (
            [(200, BETA, MES), (196, BETA, MES)],
            [*_linhas(BETA, 100, 100), *_linhas(None, 100, 100)],
            200,
        ),
        (
            [(150, BETA, None), (147, BETA, None)],
            [
                (100, BETA, None),
                (100, BETA, "2026-01"),
                (100, BETA, "2026-04"),
                (100, None, None),
                (100, None, "2026-04"),
            ],
            100,
        ),
        # a empresa só com documentos também conta: a sobra dela pode ser de uma linha sem CNPJ
        (
            [(100, None, "2026-01"), (100, OMEGA, "2026-02-10"), (100, OMEGA, MES)],
            [(100, BETA, "2026-02-10"), (100, None, None), (100, None, "2026-02-20")],
            200,
        ),
        # os pagamentos do dia ficam no dia, e não no mês do documento que os comprova
        (
            [(200, GAMA, FEVEREIRO), (100, None, None), (100, None, "2026-04")],
            [
                (100, GAMA, "2026-02-20"),
                (100, GAMA, "2026-02-20"),
                (100, BETA, "2026-02-20"),
                (100, None, MES),
            ],
            100,
        ),
        # duas em dia: a maior primeiro, e a de menor CNPJ se empatam, em qualquer ordem dos fatos
        (
            [(700, BETA, None), (100, OMEGA, None), (300, OMEGA, FEVEREIRO)],
            [
                (100, BETA, MES),
                (300, BETA, "2026-04"),
                *_linhas(OMEGA, 100, 100, 100),
                (100, GAMA, None),
                (450, None, FEVEREIRO),
            ],
            200,
        ),
        (
            [
                (500, BETA, None),
                *_linhas(OMEGA, 100, 200),
                (100, OMEGA, FEVEREIRO),
                (100, OMEGA, MES),
            ],
            [
                (100, BETA, MES),
                (300, BETA, "2026-04"),
                *_linhas(OMEGA, 100, 100, 100),
                (100, GAMA, None),
                (200, None, FEVEREIRO),
            ],
            200,
        ),
        (
            [(400, BETA, None), (300, OMEGA, None), (100, None, MES)],
            [
                (300, BETA, "2026-02-10"),
                (100, BETA, "2026-04"),
                (100, OMEGA, MARCO),
                (100, OMEGA, MARCO),
                (300, None, "2026-02-20"),
            ],
            100,
        ),
    ],
)
async def test_com_divisoes_demais_a_conta_e_a_mesma_da_exata(
    monkeypatch: pytest.MonkeyPatch, documentos: list[_Valor], linhas: list[_Valor], falta: int
) -> None:
    # os menores casos em que tirar uma parte da conta muda o que se cobra
    for limite in (10**9, 300):
        monkeypatch.setattr(v15, "MAX_DIVISOES", limite)
        assert await _cobrado(LUCROS, documentos, linhas) == falta
        assert await _cobrado(LUCROS, documentos[::-1], linhas[::-1]) == falta


@pytest.mark.parametrize("meses", [4, 11])  # com onze, as divisões passam do limite
async def test_a_linha_sem_cnpj_nem_data_pode_ser_o_total_do_ano_da_empresa_em_dia(
    meses: int,
) -> None:
    pagos: list[_Valor] = [(100, OMEGA, f"2026-{mes:02}-10") for mes in range(1, meses + 1)]
    for total, falta in ((100 * meses, 0), (2300, 2300 - 100 * meses)):
        assert await _cobrado(LUCROS, pagos, [*pagos, (total, None, None)]) == falta
    # a de outra data não está no total: a conta dela não muda com a OMEGA
    assert await _cobrado(LUCROS, pagos, [*pagos, (100, None, "2026-12-15")]) == 100


@pytest.mark.parametrize("pagamentos", [8, 9])  # com nove, as divisões passam do limite
async def test_um_pagamento_a_mais_nao_apaga_a_cobranca(pagamentos: int) -> None:
    documentos = [(350, BETA, MARCO), (350, None, MES)]
    linhas = _em_abril(BETA, *[35] * pagamentos)
    for ordem in product((documentos, documentos[::-1]), (linhas, linhas[::-1])):
        assert await _cobrado(LUCROS, *ordem) == 35 * pagamentos


async def test_o_documento_sem_cnpj_vale_tambem_para_a_empresa_que_so_cabe_sem_ele() -> None:
    # sozinha, a BETA cabe na conta exata; com o documento sem CNPJ, passa do limite. As duas contas
    # da ajuda dele são a mesma: senão, a diferença entre elas pareceria renda sem documento
    iguais = [1000, 1500, 2200, 3300, 5000, 7500]
    informes = _linhas(BETA, 140, 240, 440, *iguais)
    linhas = _linhas(BETA, 100, 200, 400, 100, *iguais)
    assert await _cobrado(LUCROS, informes, linhas) == 100
    for valor in (100, 90):
        assert await _cobrado(LUCROS, [*informes, (valor, None, None)], linhas) == 0


@pytest.mark.parametrize(
    ("informe", "falta"),
    [
        (1200, 0),
        # a diferença está mais perto de nada do que de uma linha inteira: é divergência
        (1170, 0),
        (1150, 0),  # no meio, como na conta exata: o informe comprova mais linhas
        (1230, 0),
        # e daqui em diante, de uma linha sem documento
        (1149, 51),
        (1100, 100),
    ],
)
async def test_com_linhas_demais_a_diferenca_pequena_do_informe_e_divergencia(
    monkeypatch: pytest.MonkeyPatch, informe: int, falta: int
) -> None:
    monkeypatch.setattr(v15, "MAX_DIVISOES", 0)
    linhas = _linhas(BETA, *[100] * 12)
    assert await _cobrado(LUCROS, _linhas(BETA, informe), linhas) == falta
    # quem diz o que é uma linha inteira é a menor delas
    assert await _cobrado(LUCROS, _linhas(BETA, informe + 1000), [*linhas, (1000, BETA, None)]) == (
        falta
    )


async def test_com_linhas_demais_a_soma_das_empresas_segue_a_regra_do_resto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(v15, "MAX_DIVISOES", 0)
    # a diferença de 30 do informe da BETA continua sendo divergência, com a falta da GAMA ao lado
    linhas = [*_linhas(BETA, *[100] * 12), *_linhas(GAMA, *[5] * 12)]
    assert await _cobrado(LUCROS, _linhas(BETA, 1170), linhas) == 60
    # e duas leituras do mesmo extrato, sem CNPJ, só comprovam uma linha
    extratos = _linhas(None, 200, 200)
    assert await _cobrado(EXTERIOR, extratos, _linhas(BETA, 300, 200)) == 300


@pytest.mark.parametrize("copias", [(), (2672,), (2600,), (2672, 2600)])
async def test_com_linhas_demais_a_segunda_leitura_do_informe_nao_muda_a_conta(
    copias: tuple[int, ...],
) -> None:
    # falta o pagamento de 205, e não a diferença do informe para a soma das linhas, que é 224
    linhas = _linhas(BETA, 205, 202, 256, 350, 403, 308, 253, 354, 200, 108, 257)
    assert await _cobrado(LUCROS, _linhas(BETA, 2672, *copias), linhas) == 205


async def test_com_muitas_empresas_a_conta_nao_recomeca_a_cada_uma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contas: list[int] = []
    sem_documento = v15._sem_documento

    def conta(*args: Any, **kwargs: Any) -> Any:
        contas.append(1)
        return sem_documento(*args, **kwargs)

    monkeypatch.setattr(v15, "_sem_documento", conta)
    empresas = [f"{n:014}" for n in range(1, 41)]
    informes = [(1200, cnpj, None) for cnpj in empresas]
    # a vinte delas falta um pagamento, e as outras estão em dia
    linhas = [f for n, c in enumerate(empresas) for f in _linhas(c, *[100] * (13 - n % 2))]
    assert await _cobrado(LUCROS, informes, [*linhas, *_linhas(None, 700, 700)]) == 3400
    assert len(contas) < 10 * len(empresas)


async def test_com_linhas_demais_cada_empresa_em_falta_se_confere_sozinha() -> None:
    # a OMEGA, pelo valor: o que passa dos informes. A BETA cabe na conta exata, com as duas provas:
    # o informe de 700 é o das linhas de 400 e 300, e não o da linha de 650, a de valor mais próximo
    informes = [*_linhas(OMEGA, 300, 400), *_linhas(BETA, 700)]
    linhas = [*_linhas(OMEGA, *[100] * 11), *_linhas(BETA, 400, 300, 650)]
    assert await _cobrado(LUCROS, informes, linhas) == 400 + 650
    # o informe de 750 é o das linhas de 250 e 500: o de 800 já tem a linha do mesmo valor
    da_beta = _linhas(BETA, 750, 800), _linhas(BETA, 250, 500, 800)
    assert await _cobrado(LUCROS, informes[:2] + da_beta[0], linhas[:11] + da_beta[1]) == 400
    # e a diferença de cada linha para o documento sem CNPJ dela é divergência, e não falta
    sem_cnpj = _linhas(None, 140, 130)
    assert await _cobrado(LUCROS, [*informes, *sem_cnpj], [*linhas, *_linhas(GAMA, 150, 140)]) == (
        400 + 650
    )


@pytest.mark.parametrize("sem_cnpj", [0, 2])
async def test_a_conta_exata_de_cada_empresa_respeita_o_limite(
    monkeypatch: pytest.MonkeyPatch, sem_cnpj: int
) -> None:
    # é o limite que segura o tempo da regra: contam a conta sem os documentos sem CNPJ e a com cada
    exata, comparadas = v15._exata, []

    def contada(fatos: Sequence[v15._Fato], ctx: v15._Contexto) -> Decimal:
        comparadas.append(v15._divisoes([fatos], (), ctx))
        return exata(fatos, ctx)

    monkeypatch.setattr(v15, "_exata", contada)
    informes = [*_linhas(BETA, 100, 200), *_linhas(None, *[50] * sem_cnpj)]
    em_dia = _linhas(OMEGA, 500, 600), _linhas(OMEGA, *[100] * 11) + _linhas(None, 100)
    for maximo in (100, 3_000, 10_000, 100_000):
        monkeypatch.setattr(v15, "MAX_DIVISOES", maximo)
        comparadas.clear()
        assert await _cobrado(LUCROS, informes, _linhas(BETA, *[100] * 8))
        assert sum(comparadas) <= maximo
        comparadas.clear()  # e os totais da empresa em dia
        assert await _cobrado(LUCROS, *em_dia) == 100
        assert sum(comparadas) <= maximo


async def test_a_cobranca_nao_depende_da_ordem_dos_fatos() -> None:
    # o comprovante sem o CNPJ está tão perto da linha de uma empresa quanto da outra
    linhas = [(200, BETA, None), (50, BETA, MES), (150, OMEGA, MARCO), (150, BETA, MARCO)]
    comprovante = [(100, None, MARCO)]
    cobrados = {await _cobrado(LUCROS, comprovante, [*ordem]) for ordem in permutations(linhas)}
    assert len(cobrados) == 1


async def test_o_documento_de_uma_via_sem_cnpj_vale_para_a_renda_igual_de_uma_empresa() -> None:
    # um dos lados tem o documento do ano: não se cobra o informe de uma renda já documentada
    for com_cnpj, sem_cnpj in (((), [(3, INFORME_PJ)]), ([(3, INFORME_PJ)], ())):
        a = await _um(_fato("a", "700000.00", docs=com_cnpj),
                      _fato("b", "700000.00", cnpj=None, docs=sem_cnpj))  # fmt: skip
        assert (a.situacao, a.documentos) == (ATENCAO, (f"Documento:{_h(3)}",))
    # o informe sem CNPJ lido comprova a renda declarada de uma empresa, com os demais informes
    juros = _fato("j", "60000.00", "rendimento_exclusivo", docs=[(4, INFORME_FINANCEIRO)])
    c = await _um(_fato("a", "350000.00"), _fato("b", "200000.00", docs=(), cnpj=OMEGA),
                  _fato("c", "200000.00", cnpj=None, docs=[(3, INFORME_PJ)]), juros)  # fmt: skip
    assert (c.situacao, "ano: R$ 610.000,00" in c.explicacao) == (ATENCAO, True)
    # dois informes sem CNPJ, de mesmo valor, podem ser das duas empresas declaradas, e não vias
    d = await _um(_fato("a", "400000.00", docs=()), _fato("b", "380000.00", docs=(), cnpj=OMEGA),
                  _fato("c", "400000.00", cnpj=None, docs=[(3, INFORME_PJ)]),
                  _fato("d", "400000.00", cnpj=None, docs=[(4, INFORME_PJ)]))  # fmt: skip
    assert d.situacao == ATENCAO
    # um informe é de uma empresa só, qualquer que seja o valor: a outra continua cobrada
    gama = _fato("g", "300000.00", LUCROS, cnpj=GAMA, docs=[(9, INFORME_PJ)])
    for da_beta, da_omega, do_informe, falta in (
        ("400000.00", "400000.00", "400000.00", "400.000,00"),
        ("400000.00", "400000.00", "800000.00", "400.000,00"),
        ("100000.00", "300000.00", "350000.00", "100.000,00"),
    ):
        b = await _um(gama, _fato("a", da_beta, docs=()), _fato("b", da_omega, docs=(), cnpj=OMEGA),
                      _fato("c", do_informe, cnpj=None, docs=[(3, INFORME_PJ)]))  # fmt: skip
        assert (b.situacao, f"de PJ, R$ {falta} (" in b.explicacao) == ("pendente", True), (
            do_informe
        )


@pytest.mark.parametrize(("velho", "novo"), [("a", "b"), ("b", "a")])
async def test_a_cobranca_de_suporte_nao_depende_da_ordem_dos_ids(velho: str, novo: str) -> None:
    # revisão do Coruja (#218, item 5): a mesma renda com o informe de 2025 e com o de 2026
    antigo = _fato(velho, "700000.00", ano=2026, docs=[(2, INFORME_PJ, 2025)])
    atual = _fato(novo, "700000.00", ano=2026, docs=[(3, INFORME_PJ)])
    a = await _um(antigo, atual)
    assert a.situacao == ATENCAO
    assert f"Documento:{_h(3)}" in a.documentos
    assert (await _um(antigo)).situacao == "pendente"  # só com o antigo, o do ano é cobrado


async def test_total_anual_ja_inclui_os_pagamentos_datados_da_mesma_empresa() -> None:
    def pago(mes: str, valor: str, n: int, **kw: Any) -> dict[str, Any]:
        return _fato(f"m{mes}", valor, LUCROS, docs=[(n, INFORME_PJ)], data=f"2026-{mes}-10", **kw)

    anual = _fato("anual", "500000.00", LUCROS, docs=[(9, INFORME_PJ)])
    meses = [pago("03", "200000.00", 1), pago("04", "200000.00", 2)]
    # 500 mil no ano, dos quais 400 mil datados: não são 900 mil
    a = await _um(anual, *meses)
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_DUVIDA)
    # conta o maior lado: com mais 150 mil de outra fonte, passa, e a soma é a certa
    b = await _um(anual, *meses, _fato("sal", "150000.00"))
    assert "Soma dos rendimentos do ano: R$ 650.000,00" in b.explicacao
    # os pagamentos datados passam do total do ano (o informe antigo): contam eles
    c = await _um(anual, *meses, pago("05", "250000.00", 3))
    assert "Soma dos rendimentos do ano: R$ 650.000,00" in c.explicacao
    # controles: só datados somam entre si; de outra empresa, não se incluem
    assert (await _um(*meses, pago("05", "200000.01", 3))).situacao == ATENCAO
    assert (await _um(anual, pago("03", "200000.00", 1, cnpj=OMEGA))).situacao == ATENCAO


async def test_fato_a_mais_nunca_enfraquece_e_os_ids_nao_decidem() -> None:
    """Propriedade: com a parcela certa acima do limite, nenhum fato a mais (repetido, proposto,
    ambíguo, de fora, datado ou anual) tira o achado nem o manda para os sinalizados."""
    # o caso que motivou: o pagamento de fonte proposta, da mesma empresa e maior que o anual
    anual = _fato("anual", "700000.00", LUCROS)
    datado = _fato("d", "900000.00", LUCROS, docs=[(4, DEMONSTRACOES)], data="2026-03-10")
    a = await _um(anual, datado)
    assert (a.situacao, a.status_grafo1) == (ATENCAO, ())
    assert "R$ 700.000,00" in a.explicacao
    # e o de mesmo valor, com documento de tipo proposto, contra o certo sem documento
    b = await _um(_fato("z", "700000.00", LUCROS, docs=()),
                  _fato("a", "700000.00", LUCROS, docs=[(4, DEMONSTRACOES)]))  # fmt: skip
    assert (b.situacao, b.status_grafo1) == ("pendente", ())

    sorteio = random.Random(16)  # noqa: S311  (semente fixa, só para variar os casos)
    fontes = [(), ((1, INFORME_PJ),), ((2, INFORME_PJ, 2025),), ((3, DEMONSTRACOES),),
              ((4, INFORME_FINANCEIRO), (5, DEMONSTRACOES))]  # fmt: skip

    def qualquer(n: int) -> dict[str, Any]:
        return _fato(
            f"f{n}",
            sorteio.choice(["100000.00", "300000.00", "600000.00", "600000.01", "900000.00"]),
            sorteio.choice([PJ, LUCROS, CONTROLADA, "rendimento_isento", "ganho_capital", None]),
            docs=sorteio.choice(fontes),
            cnpj=sorteio.choice([BETA, OMEGA, None]),
            data=sorteio.choice([None, None, "2026-03-10", "2026-04-10"]),
            pessoas=sorteio.choice([(TITULAR,), (DEPENDENTE,), (DE_FORA,), ()]),
        )

    def nivel(achados: list[Achado]) -> int:
        """0: nada; 1: inconclusivo; 2: só com fonte proposta; 3: certo."""
        if not achados:
            return 0
        if achados[0].situacao == "inconclusivo":
            return 1
        return 2 if achados[0].status_grafo1 else 3

    vistos: set[int] = set()
    for _ in range(600):
        fatos = [qualquer(n) for n in range(sorteio.randint(1, 5))]
        antes = await _v15(*fatos)
        assert nivel(await _v15(*fatos, qualquer(9))) >= nivel(antes), fatos
        vistos.add(nivel(antes))
        # os ids não decidem nada: embaralhá-los (e, com eles, a ordem em que a consulta traz os
        # fatos) não muda a situação nem o texto
        ids = [f["id"] for f in fatos]
        trocados = [
            {**f, "id": x} for f, x in zip(sorteio.sample(fatos, len(fatos)), ids, strict=True)
        ]
        depois = await _v15(*trocados)
        assert [(a.situacao, a.explicacao) for a in depois] == [
            (a.situacao, a.explicacao) for a in antes
        ], fatos
    assert vistos == {0, 1, 2, 3}  # o sorteio passou por todos os casos


def _mundo(sorteio: random.Random, *, todos_com_documento: bool = False, cnpj_lido: bool = False,
           divergente: bool = False) -> tuple[list[dict[str, Any]], Decimal, Decimal]:  # fmt: skip
    """Uma renda verdadeira e leituras dela: a declaração (cada renda no máximo uma vez, inteira,
    em duas ou três linhas, por pagamento ou consolidada com as outras) e os documentos (o informe
    ou os comprovantes de todos os pagamentos, a segunda via, a versão antiga), com ou sem o CNPJ.
    ``divergente``: cada linha declarada difere da renda; até o triplo, se é uma só por renda.
    Devolve os fatos, a renda verdadeira e quanto se declarou da renda sem documento, ou só com a
    versão antiga dele."""
    fatos: list[dict[str, Any]] = []
    verdade = falta = Decimal(0)
    docs = iter(range(10, 1000))
    formas = ["inteira", "linhas", "pagos", "fora"]
    # na soma conta a maior leitura: só a menos ela não passa da renda verdadeira
    fatores = [Decimal(x) for x in (("0.5", "1", "1.02") if divergente else ("1", "1", "0.9"))]
    if divergente and sorteio.random() < 0.5:
        formas, fatores = ["inteira", "fora"], [*fatores, Decimal(3)]

    def le(valor: Decimal, natureza: str, pessoa: Any, cnpj: str | None, tipo: str | None,
           data: str | None = None) -> None:  # fmt: skip
        doc = [(next(docs), tipo)] if tipo else ()
        fatos.append(_fato(f"f{len(fatos):03}", str(valor), natureza, docs=doc, cnpj=cnpj,
                           data=data, pessoas=[pessoa]))  # fmt: skip

    def talvez(cnpj: str | None) -> str | None:
        return cnpj if cnpj_lido or sorteio.random() < 0.6 else None

    def parcela(valor: Decimal) -> Decimal:
        return valor * sorteio.choice(fatores) if divergente else valor

    for pessoa in (TITULAR, DEPENDENTE):
        for natureza, fontes, tipo in ((PJ, (BETA, OMEGA, GAMA), INFORME_PJ),
                                       (LUCROS, (BETA, OMEGA, GAMA), INFORME_PJ),
                                       (EXTERIOR, (None, None, None), EXTRATO_EXTERIOR)):  # fmt: skip
            valores = sorteio.sample([100, 150, 200, 350, 420], 3)
            rendas = [(cnpj, Decimal(v) * 1000) for cnpj, v in zip(fontes, valores, strict=True)]
            rendas = rendas[: sorteio.randint(0, 3)]
            verdade += sum((v for _, v in rendas), Decimal(0))
            consolidada = sorteio.random() < 0.15
            if consolidada and rendas:
                tudo = sum((v for _, v in rendas), Decimal(0))
                le(
                    tudo * (sorteio.choice(fatores) if divergente else 1),
                    natureza,
                    pessoa,
                    None,
                    None,
                )
            for cnpj, valor in rendas:
                parte = valor / 4
                pagos = [("2026-03-10", parte), ("2026-04-10", valor - parte)]
                antes = len(fatos)
                forma = "fora" if consolidada else sorteio.choice(formas)
                declarado = talvez(cnpj)
                if forma == "inteira":  # às vezes difere do informe
                    le(valor * sorteio.choice(fatores), natureza, pessoa, declarado, None)
                elif forma == "linhas":  # em vigésimos da renda
                    cortes = [0, *sorted(sorteio.sample(range(1, 20), sorteio.randint(1, 2))), 20]
                    for de, ate in pairwise(cortes):
                        le(parcela(valor * (ate - de) / 20), natureza, pessoa, declarado, None)
                elif forma == "pagos":
                    for data, v in pagos:
                        le(parcela(v), natureza, pessoa, declarado, None, data)
                # a soma é um piso: só com os recibos de uma renda, ela pode ficar abaixo da verdadeira
                so_recibos = not (divergente or cnpj_lido) and sorteio.random() < 0.2
                if not so_recibos and (todos_com_documento or sorteio.random() < 0.6):
                    le(valor, natureza, pessoa, talvez(cnpj), tipo)
                if sorteio.random() < 0.3:  # a segunda via; do informe brasileiro, talvez a antiga
                    antiga = natureza != EXTERIOR and sorteio.random() < 0.5
                    le(
                        valor * (Decimal("0.9") if antiga else 1),
                        natureza,
                        pessoa,
                        talvez(cnpj),
                        tipo,
                    )
                if so_recibos or sorteio.random() < 0.3:
                    for data, v in pagos:
                        le(v, natureza, pessoa, talvez(cnpj), tipo, data)
                da_renda = [(Decimal(f["valor"]), f) for f in fatos[antes:]]
                if not any(f["documentos"] and (v == valor or f["data"]) for v, f in da_renda):
                    linhas = (v for v, f in da_renda if not f["documentos"])
                    falta += valor if consolidada else sum(linhas, Decimal(0))
    sorteio.shuffle(fatos)
    return fatos, verdade, falta


async def test_so_a_fonte_proposta_que_aumenta_a_soma_e_citada() -> None:
    outro = "TD-OUTRO"
    tipos = {**TIPOS, outro: ["proposto", "aprovado"]}
    certo = _fato("c", "300000.00", LUCROS)
    repetido = _fato("p", "300000.00", LUCROS, docs=[(2, outro)])
    controlada = _fato("k", "400000.00", CONTROLADA, cnpj=None, docs=[(3, DEMONSTRACOES)])
    a = await _um(certo, repetido, controlada, tipos=tipos)
    assert (a.situacao, a.status_grafo1) == (ATENCAO, ("proposto",))
    assert [v.para for v in a.vinculos] == [f"TipoDocumento:{DEMONSTRACOES}"]
    assert outro not in a.explicacao
    assert "R$ 400.000,00 são de documento de tipo ainda proposto" in a.explicacao


async def test_a_soma_certa_nunca_passa_da_renda_verdadeira() -> None:
    """Oráculo: com a renda verdadeira exatamente no limite, nenhuma combinação de leituras
    repetidas dela diz que ele foi ultrapassado."""
    sorteio = random.Random(218)  # noqa: S311
    vistos = set()
    for _ in range(500):
        fatos, verdade, _ = _mundo(sorteio)
        achados = await _v15(*fatos, limite=str(verdade))
        assert {a.situacao for a in achados} <= {"inconclusivo"}, (verdade, fatos)
        vistos.add(len(achados))
    assert vistos == {0, 1}


async def test_sem_repeticao_a_soma_e_a_cobranca_sao_exatas() -> None:
    """Oráculo: rendas que só podem ser diferentes, cada uma lida uma vez. A soma certa é a
    verdadeira, e se cobra exatamente a que não tem documento."""
    sorteio = random.Random(16)  # noqa: S311
    tipos = {PJ: INFORME_PJ, LUCROS: INFORME_PJ, EXTERIOR: EXTRATO_EXTERIOR}
    vistos = set()

    def renda(n: int, natureza: str, forma: str, pessoa: Any) -> dict[str, Any]:
        """A ``n``-ésima renda: o que a separa das outras depende da forma."""
        com = forma == "bancos" or (forma != "declaração" and sorteio.random() < 0.7)
        cnpj = {"empresas": [BETA, OMEGA, GAMA][n], "bancos": None}.get(
            forma, sorteio.choice([BETA, None])
        )
        doc = sorteio.randrange(10, 10**9)
        return _fato(f"f{doc}", f"{100_000 + 1_000 * n}.00", natureza, cnpj=cnpj, pessoas=[pessoa],
                     docs=[(doc, tipos[natureza])] if com else (),
                     data=f"2026-0{n + 1}-10" if forma == "datas" else None)  # fmt: skip

    for _ in range(500):
        fatos = []
        for pessoa in (TITULAR, DEPENDENTE):
            for natureza in tipos:
                formas = ["empresas", "datas", "declaração"] + ["bancos"] * (natureza == EXTERIOR)
                forma = sorteio.choice(formas)
                fatos += [renda(n, natureza, forma, pessoa) for n in range(sorteio.randint(0, 3))]
        if not fatos:
            continue
        verdade = sum(Decimal(f["valor"]) for f in fatos)
        falta = sum(Decimal(f["valor"]) for f in fatos if not f["documentos"])
        a = await _um(*fatos, limite=str(verdade - Decimal("0.01")))
        assert f"Soma dos rendimentos do ano: {reais(Decimal(verdade))}." in a.explicacao, fatos
        assert _total_cobrado(a) == falta, fatos
        assert a.situacao == ("pendente" if falta else ATENCAO), fatos
        vistos.add(a.situacao)
    assert vistos == {"pendente", ATENCAO}


async def test_com_todos_os_documentos_nada_e_cobrado() -> None:
    """Oráculo: cada renda tem o informe do ano ou todos os comprovantes, com ou sem o CNPJ lido, e
    a declaração a repete de qualquer forma. Nunca falta documento, nem com valores divergentes; com
    o CNPJ lido, a soma certa é a verdadeira."""
    sorteio = random.Random(132)  # noqa: S311
    for _ in range(200):
        for divergente in (False, True):
            fatos, verdade, _ = _mundo(sorteio, todos_com_documento=True, divergente=divergente)
            if verdade:
                assert (await _um(*fatos, limite="1.00")).situacao == ATENCAO, fatos
        fatos, verdade, _ = _mundo(sorteio, todos_com_documento=True, cnpj_lido=True)
        if verdade:
            a = await _um(*fatos, limite=str(verdade - Decimal("0.01")))
            assert a.situacao == ATENCAO, (verdade, fatos)


async def test_a_cobranca_nunca_passa_do_que_falta() -> None:
    """Oráculo: declarada a renda certa, ou menos, a V15 cobra no máximo as linhas da renda sem o
    documento certo."""
    sorteio = random.Random(235)  # noqa: S311
    vistos = set()
    for _ in range(200):
        fatos, _, falta = _mundo(sorteio)
        for a in await _v15(*fatos, limite="0.01"):
            cobrado = _total_cobrado(a)
            assert cobrado <= falta, (cobrado, falta, fatos)
            vistos.add((falta > 0, cobrado == falta))
    assert vistos == {(False, True), (True, True), (True, False)}


def test_toda_natureza_do_extrator_e_do_spec_esta_classificada() -> None:
    """Natureza nova sem classificação deixaria a V15 em dúvida em silêncio: quebra aqui."""
    do_extrator = {f.natureza for fatos in _FATOS.values() for f in fatos}
    do_spec = {f.natureza for d in carregar_spec(SPEC_PADRAO).dossies for f in d.fatos}
    grupos = [set(SOMA), DEDUZIDOS, AMBIGUOS, FORA]
    assert do_extrator | do_spec <= set().union(*grupos)
    assert sum(map(len, grupos)) == len(set().union(*grupos))  # cada uma num grupo só


# --------------------------------------------------------------------------- guardas


@pytest.mark.parametrize("bruto", ["abc", "", None, "0", "-10"])
async def test_valor_ilegivel_ou_nao_positivo_e_ignorado(bruto: Any) -> None:
    assert await _v15(_fato("sal", "600000.00"), _fato("x", bruto)) == []


async def test_sem_ano_v15_rejeitada_ou_dossie_inexistente_nao_aponta() -> None:
    assert await _v15(_fato("sal", "900000.00"), ano=None) == []
    leitor = _Leitor([_fato("sal", "900000.00")], vazio=True)
    assert await V15().avaliar(leitor, "D") == []  # type: ignore[arg-type]
    assert leitor.chamadas == [{"dossie": "D", "ecac": "ecac", "ata": ATA}]
