"""V15 (#132): rendimentos totais acima de R$ 600 mil. Leitor falso, dados SINTÉTICOS."""

from __future__ import annotations

import random
from typing import Any

import pytest

from irpf_ai.agents.extrator.grafo import _FATOS
from irpf_ai.checks.verificador.contrato import ATENCAO, Achado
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
BETA, OMEGA = "11111111000111", "22222222000122"
TITULAR = {"id": "pseudo-titular", "titular": True, "dependente": False}
DEPENDENTE = {"id": "pseudo-dependente", "titular": False, "dependente": True}
DE_FORA = {"id": "outra", "titular": False, "dependente": False}
PJ = "rendimento_tributavel_pj"
LUCROS = "lucros_dividendos"
CONTROLADA = "lucro_controlada_exterior"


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
    a = await _um(sal, _fato("d", "300000.00", docs=[(3, INFORME_PJ)], pessoas=[DEPENDENTE]))
    assert a.situacao == ATENCAO
    assert "R$ 700.000,00. Inclui R$ 300.000,00 de dependentes." in a.explicacao
    assert "dependentes" not in (await _um(_fato("sal", "700000.00"))).explicacao


async def test_segunda_via_do_informe_nao_soma_de_novo() -> None:
    sal = _fato("sal", "400000.00")
    a = await _um(sal, _fato("sal2", "400000.00", docs=[(3, INFORME_PJ)]))
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_DUVIDA)
    assert f"R$ 400.000,00 {DUVIDAS['repetido']}" in a.explicacao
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
    # controles: outra empresa, outro beneficiário, outro valor ou outro dia não são segunda via
    for outro in (_fato("b", "400000.00", docs=[(3, INFORME_PJ)], cnpj=OMEGA),
                  _fato("b", "400000.00", docs=[(3, INFORME_PJ)], pessoas=[DEPENDENTE]),
                  _fato("b", "400000.01", docs=[(3, INFORME_PJ)])):  # fmt: skip
        assert (await _um(sal, outro)).situacao == ATENCAO
    outro_dia = _fato("r", "400000.00", LUCROS, docs=[(3, INFORME_PJ)], data="2026-03-11")
    assert (await _um(pago[0], outro_dia)).situacao == ATENCAO


async def test_total_anual_igual_aos_pagamentos_conta_o_lado_com_documento() -> None:
    # empate de valor: o suporte de um lado basta, e nada é cobrado (nem conforme o id)
    for a, d in (("a", "z"), ("z", "a")):
        for docs_anual, docs_pago in (((), [(2, INFORME_PJ)]), ([(2, INFORME_PJ)], ())):
            anual = _fato(a, "700000.00", LUCROS, docs=docs_anual)
            pago = _fato(d, "700000.00", LUCROS, docs=docs_pago, data="2026-03-10")
            assert (await _um(anual, pago)).situacao == ATENCAO


async def test_fato_sem_cnpj_pode_ser_de_empresa_conhecida() -> None:
    # a renda declarada sem empresa e o informe que chega depois: pode ser a mesma
    informe = _fato("inf", "400000.00", LUCROS)
    assert (await _um(informe, _fato("d", "400000.00", LUCROS, cnpj=None, docs=()))).situacao == (
        "inconclusivo"
    )
    # de outro valor, também sem data, soma; e a hipótese é por empresa: não apaga as outras
    assert (await _um(informe, _fato("d", "300000.00", LUCROS, cnpj=None))).situacao == ATENCAO
    omega = _fato("ome", "300000.00", LUCROS, cnpj=OMEGA, docs=[(2, INFORME_PJ)])
    a = await _um(informe, omega, _fato("d", "400000.00", LUCROS, cnpj=None, docs=()))
    assert (a.situacao, "R$ 700.000,00" in a.explicacao) == (ATENCAO, True)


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
            sorteio.choice(["100000.00", "300000.00", "600000.00", "900000.00"]),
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
        # os ids não decidem nada: embaralhá-los não muda a situação nem o texto
        ids = [f["id"] for f in fatos]
        trocados = [
            {**f, "id": x} for f, x in zip(fatos, sorteio.sample(ids, len(ids)), strict=True)
        ]
        depois = await _v15(*trocados)
        assert [(a.situacao, a.explicacao) for a in depois] == [
            (a.situacao, a.explicacao) for a in antes
        ], fatos
    assert vistos == {0, 1, 2, 3}  # o sorteio passou por todos os casos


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
