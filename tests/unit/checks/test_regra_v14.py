"""V14 (#132): lucros acima de R$ 50 mil no mês sem retenção nem ata. Leitor falso, SINTÉTICO."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from itertools import permutations
from random import Random
from typing import Any

import pytest

from irpf_ai.checks.verificador.regras.v14 import (
    ATA,
    CONSULTA,
    INFORME,
    MOTIVO_ATA_SEM_EMPRESA,
    MOTIVO_SEM_DISCRIMINACAO,
    V14,
)

TIPOS = [{"tipo": t, "status": ["aprovado", "aprovado"]} for t in (INFORME, ATA)]
BETA, OMEGA = "11111111000111", "22222222000122"
TITULAR = "pseudo-titular"


def _h(n: int) -> str:
    return f"{n:x}" * 64 if n < 16 else str(n)[:1] * 64


class _Leitor:
    def __init__(self, fatos: list[Any], atas: list[Any] | None = None,
                 tipos: list[Any] | None = None, ano: int | None = 2026,
                 limite: str | None = "50000.0", vazio: bool = False) -> None:  # fmt: skip
        self.linha = {"limite": limite, "tipos": TIPOS if tipos is None else tipos, "ano": ano,
                      "fatos": fatos, "atas": atas or []}  # fmt: skip
        self.vazio = vazio
        self.chamadas: list[Any] = []

    async def read(self, cypher: str, params: Any = None, **_: Any) -> list[Any]:
        assert cypher == CONSULTA
        self.chamadas.append(params)
        return [] if self.vazio else [self.linha]


def _lucro(chave: str, valor: str, data: str | None = "2026-04-15", cnpj: str | None = BETA,
           imposto: str | None = None, beneficiario: str | None = TITULAR,
           documentos: Any = ((1, INFORME),), ano: int | None = None) -> dict[str, Any]:  # fmt: skip
    return {"id": f"D/fato/{chave}", "valor": valor, "imposto": imposto, "data": data,
            "periodo": None, "ano": ano, "cnpjs": [cnpj] if cnpj else [],
            "beneficiarios": [beneficiario] if beneficiario else [],
            "documentos": [{"hash": _h(n), "tipo": t} for n, t in documentos]}  # fmt: skip


async def _v14(fatos: list[Any], **kw: Any) -> list[Any]:
    return await V14().avaliar(_Leitor(fatos, **kw), "D")


async def test_acima_do_limite_sem_retencao_nem_ata_e_pendente() -> None:
    # o caso do gabarito (CT-006): um pagamento de R$ 720 mil num mês, sem retenção nem ata
    (a,) = await _v14([_lucro("lucros", "720000.00")])
    assert (a.verificacao, a.alvo, a.situacao) == ("V14", "FatoFiscal:D/fato/lucros", "pendente")
    assert "R$ 720.000,00" in a.explicacao
    assert "2026-04" in a.explicacao
    assert a.documentos == (f"Documento:{_h(1)}",)  # o informe
    assert set(a.refs) == {f"TipoDocumento:{INFORME}", f"TipoDocumento:{ATA}"}
    assert a.status_grafo1 == ("aprovado",)


async def test_controles_de_borda_nao_apontam() -> None:
    # R$ 50 mil exatos: "superior a" é estrito
    assert await _v14([_lucro("exato", "50000.00")]) == []
    # duas empresas no mesmo mês: só somadas passam do limite, e a soma é por empresa
    duas = [_lucro("omega", "30000.00", cnpj=OMEGA), _lucro("beta", "30000.00", cnpj=BETA)]
    assert await _v14(duas) == []
    # a mesma empresa em meses diferentes não se soma
    meses = [_lucro("abr", "40000.00"), _lucro("mai", "40000.00", data="2026-05-15")]
    assert await _v14(meses) == []


async def test_dois_pagamentos_da_mesma_empresa_no_mes_se_somam() -> None:
    # art. 6º-A, § 2º: o total do mês
    pagos = [_lucro("p1", "30000.00"), _lucro("p2", "25000.00", data="2026-04-28")]
    achados = await _v14(pagos)
    assert [a.alvo for a in achados] == ["FatoFiscal:D/fato/p1", "FatoFiscal:D/fato/p2"]
    assert all(a.situacao == "pendente" and "R$ 55.000,00" in a.explicacao for a in achados)
    assert "FatoFiscal:D/fato/p2" in achados[0].refs  # cita o outro pagamento do mês


async def test_retencao_de_10_por_cento_atende_e_parcial_e_divergente() -> None:
    assert await _v14([_lucro("ok", "80000.00", imposto="8000.00")]) == []
    assert await _v14([_lucro("ok", "80000.00", imposto="7999.99")]) == []  # ±0,01
    (a,) = await _v14([_lucro("parcial", "80000.00", imposto="5000.00")])
    assert a.situacao == "divergente"
    (v,) = a.valores
    assert (v.declarado, v.no_documento, v.confere) == (Decimal("8000.00"), Decimal("5000.00"),
                                                        False)  # fmt: skip
    assert v.ref_documento == f"Documento:{_h(1)}"  # o informe
    # § 2º: o recálculo no último pagamento do mês cobre o total, e o mês está em dia
    recalculo = [_lucro("p1", "30000.00"),
                 _lucro("p2", "25000.00", imposto="5500.00", documentos=[(2, INFORME)])]  # fmt: skip
    assert await _v14(recalculo) == []


async def test_retencao_e_a_do_proprio_pagamento_e_o_achado_cita_o_mes_todo() -> None:
    # revisão do Coruja (#208, item 3) e decisão do Maestro: a retenção de A não cobre B
    a, b = (_lucro("a", "40000.00", imposto="4000.00", documentos=[(1, INFORME)]),
            _lucro("b", "40000.00", data="2026-04-28", documentos=[(2, INFORME)]))  # fmt: skip
    (achado,) = await _v14([a, b])
    assert (achado.alvo, achado.situacao, achado.valores) == ("FatoFiscal:D/fato/b", "pendente", ())
    assert achado.documentos == (f"Documento:{_h(1)}", f"Documento:{_h(2)}")  # o mês todo
    # repartida e insuficiente nos dois: cada divergência aponta para o documento do pagamento
    a2 = _lucro("a", "40000.00", imposto="2000.00", documentos=[(1, INFORME)])
    b2 = _lucro("b", "40000.00", "2026-04-28", imposto="2000.00", documentos=[(2, INFORME)])
    achados = {x.alvo: x for x in await _v14([a2, b2])}
    for alvo, h in (("FatoFiscal:D/fato/a", _h(1)), ("FatoFiscal:D/fato/b", _h(2))):
        (v,) = achados[alvo].valores
        assert (achados[alvo].situacao, v.declarado, v.no_documento) == (
            "divergente", Decimal("4000.00"), Decimal("2000.00")
        )  # fmt: skip
        assert v.ref_documento == f"Documento:{h}"


def _ata(n: int, *cnpjs: str) -> dict[str, Any]:
    return {"hash": _h(n), "cnpjs": list(cnpjs)}


async def test_ata_da_mesma_empresa_atende_e_a_de_outra_nao() -> None:
    lucro = _lucro("l", "180000.00")
    assert await _v14([lucro], atas=[_ata(3, BETA)]) == []
    (a,) = await _v14([lucro], atas=[_ata(3, OMEGA)])
    assert a.situacao == "pendente"
    # também quando o fato saiu da ata (revisão do Coruja, #218, item 2): o controle do CT-001 é
    # a ata da Beta; a emitida por outra empresa não vale, mesmo ligada ao fato
    da_ata = _lucro("l", "180000.00", documentos=[(1, INFORME), (2, ATA)])
    assert await _v14([da_ata], atas=[_ata(2, BETA)]) == []
    (b,) = await _v14([da_ata], atas=[_ata(2, OMEGA)])
    assert b.situacao == "pendente"
    # a retenção é a do informe, e não a da ata, seja qual for a ordem dos documentos
    retido = _lucro("l", "180000.00", imposto="5000.00", documentos=[(1, ATA), (2, INFORME)])
    (c,) = await _v14([retido], atas=[_ata(1, OMEGA)])
    assert c.valores[0].ref_documento == f"Documento:{_h(2)}"


async def test_ata_que_nao_identifica_a_empresa_nao_decide() -> None:
    # nem em dia, nem em falta: falta o CNPJ da ata ou o do pagamento. É o caso da ata que entra
    # pela ingestão: ninguém lê ainda quem a emitiu, e nenhum fato sai dela
    da_ata = [(1, INFORME), (2, ATA)]
    (s,) = await _v14([_lucro("l", "180000.00")], atas=[_ata(3)])
    assert (s.situacao, s.motivo) == ("inconclusivo", MOTIVO_ATA_SEM_EMPRESA)
    assert f"Documento:{_h(3)}" in s.documentos  # citada, para o consultor abrir
    for fato, ata in ((_lucro("l", "180000.00", documentos=da_ata), _ata(2)),
                      (_lucro("l", "180000.00", documentos=da_ata, cnpj=None), _ata(2, BETA))):  # fmt: skip
        (a,) = await _v14([fato], atas=[ata])
        assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_ATA_SEM_EMPRESA)
        assert f"Documento:{_h(2)}" in a.documentos
    # com a retenção de 10%, em dia, seja de quem for a ata
    retido = _lucro("l", "180000.00", documentos=da_ata, imposto="18000.00")
    assert await _v14([retido], atas=[_ata(2)]) == []
    # no mesmo mês, só o pagamento sem retenção própria fica em dúvida, e cita o outro
    (b,) = await _v14([_lucro("p1", "40000.00", imposto="4000.00", documentos=[(1, INFORME)]),
                       _lucro("p2", "40000.00", "2026-04-28",
                              documentos=[(3, INFORME), (2, ATA)])],
                      atas=[_ata(2)])  # fmt: skip
    assert (b.alvo, b.motivo) == ("FatoFiscal:D/fato/p2", MOTIVO_ATA_SEM_EMPRESA)
    assert "FatoFiscal:D/fato/p1" in b.refs


async def test_sem_confronta_da_ata_so_a_retencao_atende() -> None:
    so_informe = [{"tipo": INFORME, "status": ["aprovado", "aprovado"]}]
    com_ata = _lucro("l", "180000.00", documentos=[(1, INFORME), (2, ATA)])
    (a,) = await _v14([com_ata], tipos=so_informe, atas=[_ata(2, BETA)])
    assert (a.situacao, a.refs) == ("pendente", (f"TipoDocumento:{INFORME}",))
    proposto = [{"tipo": INFORME, "status": ["proposto", "aprovado"]}]
    (b,) = await _v14([_lucro("l", "180000.00")], tipos=proposto)
    assert b.status_grafo1 == ("proposto",)


async def test_total_anual_sem_mes_nunca_e_o_mes_dele() -> None:
    # revisão do Coruja (#208, item 2): o quadro 4.05 do informe é o total do ano
    (a,) = await _v14([_lucro("anual", "60000.00", data=None)])
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_SEM_DISCRIMINACAO)
    assert a.documentos == (f"Documento:{_h(1)}",)  # o informe citado
    # o total do ano da mesma PJ ao mesmo beneficiário até o limite: nenhum mês passou
    assert await _v14([_lucro("anual", "50000.00", data=None)]) == []
    ate = [
        _lucro("abr", "20000.00"),
        _lucro("anual", "25000.00", data=None, documentos=[(2, INFORME)]),
    ]
    assert await _v14(ate) == []
    # sem mês, 30 mil, com outro pagamento de 30 mil da mesma empresa num mês conhecido
    pagos = [_lucro("abr", "30000.00"),
             _lucro("solto", "30000.00", data=None, documentos=[(2, INFORME)])]  # fmt: skip
    achados = {a.alvo: a for a in await _v14(pagos)}
    assert set(achados) == {"FatoFiscal:D/fato/abr", "FatoFiscal:D/fato/solto"}
    # cada um cita o outro: a conclusão depende da soma dos dois (sugestão do Coruja, #208)
    assert "FatoFiscal:D/fato/solto" in achados["FatoFiscal:D/fato/abr"].refs
    assert "FatoFiscal:D/fato/abr" in achados["FatoFiscal:D/fato/solto"].refs
    assert {(a.situacao, a.motivo) for a in achados.values()} == {
        ("inconclusivo", MOTIVO_SEM_DISCRIMINACAO)
    }
    # pequeno e sem mês, sem como passar do limite: nada a dizer (o dividendo da corretora)
    assert await _v14([_lucro("div", "9100.00", data=None)]) == []
    # com a retenção própria de 10%, o sem mês fica em dia mesmo somado
    retido = [_lucro("abr", "30000.00", imposto="3000.00"),
              _lucro("solto", "30000.00", data=None, imposto="3000.00")]  # fmt: skip
    assert await _v14(retido) == []


async def test_beneficiario_fora_do_dossie_ou_sem_cnpj_nao_se_soma() -> None:
    # sem beneficiário conferido (a consulta só devolve titular ou dependente): não soma
    sem_pf = [_lucro("p1", "30000.00", beneficiario=None), _lucro("p2", "30000.00")]
    assert await _v14(sem_pf) == []
    sem_cnpj = [_lucro("p1", "30000.00", cnpj=None), _lucro("p2", "30000.00")]
    assert await _v14(sem_cnpj) == []
    # mas o pagamento que sozinho passa do limite é de UMA empresa, conhecida ou não
    (a,) = await _v14([_lucro("p", "60000.00", cnpj=None)])
    assert a.situacao == "pendente"


async def test_outro_ano_fica_fora_e_limite_vem_do_grafo() -> None:
    assert await _v14([_lucro("velho", "720000.00", data="2025-12-20")]) == []
    # o informe anual de 2025, sem data: o ano é o do próprio fato
    assert await _v14([_lucro("velho", "720000.00", data=None, ano=2025)]) == []
    assert len(await _v14([_lucro("novo", "720000.00", data=None, ano=2026)])) == 1
    # com data, vale o ano do pagamento: o de janeiro de 2026 lido no informe de 2025 entra
    (jan,) = await _v14([_lucro("jan", "60000.00", data="2026-01-10", ano=2025)])
    assert jan.situacao == "pendente"
    assert await _v14([_lucro("l", "60000.00")], limite="70000.0") == []
    (a,) = await _v14([_lucro("l", "60000.00")], limite=None)  # sem limite: o da lei
    assert a.situacao == "pendente"


async def test_v14_rejeitada_ou_dossie_inexistente_nao_aponta() -> None:
    leitor = _Leitor([_lucro("l", "720000.00")], vazio=True)
    assert await V14().avaliar(leitor, "D") == []
    (params,) = leitor.chamadas
    assert (params["dossie"], params["natureza"], params["ata"]) == ("D", "lucros_dividendos", ATA)


@pytest.mark.parametrize("bruto", ["abc", "", None, "0", "-10"])
async def test_valor_ilegivel_ou_nao_positivo_e_ignorado(bruto: Any) -> None:
    assert await _v14([_lucro("l", bruto)]) == []


async def test_documento_de_tipo_rejeitado_nao_entra_na_soma_nem_e_citado() -> None:
    # revisão do Coruja (#208, item 1): sem o CONFRONTA do informe (rejeitado ou ausente), o
    # fato sustentado só por ele não alimenta achado; o fato sem documento entra pela declaração
    so_ata = [{"tipo": ATA, "status": ["aprovado", "aprovado"]}]
    assert await _v14([_lucro("l", "720000.00")], tipos=so_ata) == []
    (a,) = await _v14([_lucro("l", "720000.00", documentos=())], tipos=so_ata)
    assert (a.situacao, a.documentos, a.refs) == ("pendente", (), (f"TipoDocumento:{ATA}",))
    # documento de tipo fora do CONFRONTA da V14 (informe financeiro): também não entra
    fora = _lucro("l", "720000.00", documentos=[(3, "TD-INFORME-FINANCEIRO")])
    assert await _v14([fora]) == []
    # nem com uma ata ligada a ele, que não diz o pagamento (#261)
    com_ata = _lucro("l", "720000.00", documentos=[(1, INFORME), (2, ATA)])
    assert await _v14([com_ata], tipos=so_ata, atas=[_ata(2, OMEGA)]) == []
    da_ata = _lucro("l", "720000.00", documentos=[(2, ATA)])  # e o que só tem a ata, rejeitada
    assert await _v14([da_ata], tipos=TIPOS[:1]) == []


# ------------------------------------------- o mesmo pagamento em mais de um documento (#221)


def _vias(valor: str, *numeros: int, **kw: Any) -> list[dict[str, Any]]:
    """O mesmo pagamento, lido de um informe por número."""
    return [_lucro(f"via{n}", valor, documentos=[(n, INFORME)], **kw) for n in numeros]


async def test_o_mesmo_pagamento_em_dois_documentos_conta_uma_vez() -> None:
    # R$ 30 mil em 15/04, lidos de dois documentos: nenhum mês passou de R$ 50 mil
    assert await _v14(_vias("30000.00", 1, 2)) == []
    assert await _v14(_vias("30000.00", 1, 2, 3)) == []
    # também o da declaração, que não tem documento, e o que só diz o mês
    assert await _v14([_lucro("declarado", "30000.00", documentos=()), *_vias("30000.00", 1)]) == []
    so_o_mes = [{**f, "periodo": "2026-04"} for f in _vias("30000.00", 1, 2, data=None)]
    assert await _v14(so_o_mes) == []
    # controle: sem data é o total do ano, que pode não ser o mesmo (#218)
    totais = await _v14(_vias("30000.00", 1, 2, data=None))
    assert [x.situacao for x in totais] == ["inconclusivo", "inconclusivo"]


async def test_o_achado_do_pagamento_repetido_cita_os_dois_documentos() -> None:
    (a,) = await _v14(_vias("60000.00", 1, 2))
    assert a.situacao == "pendente"
    assert "R$ 60.000,00" in a.explicacao
    assert a.documentos == (f"Documento:{_h(1)}", f"Documento:{_h(2)}")
    assert (a.alvo, a.refs[-1]) == ("FatoFiscal:D/fato/via1", "FatoFiscal:D/fato/via2")


@pytest.mark.parametrize(
    ("documentos", "outro"),
    [
        ([(1, INFORME)], {"data": "2026-04-16"}),
        ([(1, INFORME)], {"valor": "30000.01"}),
        # duas linhas do mesmo documento, ou da declaração, são dois pagamentos
        ([(1, INFORME)], {"documentos": [(1, INFORME)]}),
        ((), {"documentos": ()}),
    ],
)
async def test_outro_pagamento_continua_somando(documentos: Any, outro: dict[str, Any]) -> None:
    b = _lucro("b", **{"valor": "30000.00", "documentos": [(2, INFORME)], **outro})
    achados = await _v14([_lucro("a", "30000.00", documentos=documentos), b])
    assert [(x.alvo, x.situacao) for x in achados] == [
        ("FatoFiscal:D/fato/a", "pendente"),
        ("FatoFiscal:D/fato/b", "pendente"),
    ]


def _so_o_mes(fato: dict[str, Any], mes: str = "2026-04") -> dict[str, Any]:
    return {**fato, "data": None, "periodo": mes}


async def test_o_documento_que_so_diz_o_mes_e_o_pagamento_datado_dele() -> None:
    a, b = _vias("30000.00", 1, 2)
    for ordem in ([a, _so_o_mes(b)], [_so_o_mes(a), b]):
        assert await _v14(ordem) == []
    # acima do limite: um só achado, com os dois documentos
    a, b = _vias("60000.00", 1, 2)
    for ordem in ([a, _so_o_mes(b)], [_so_o_mes(a), b]):
        (x,) = await _v14(ordem)
        assert x.documentos == (f"Documento:{_h(1)}", f"Documento:{_h(2)}")
        assert "R$ 60.000,00 pagos" in x.explicacao
    # a retenção pode estar no que só diz o mês
    assert await _v14([a, _so_o_mes({**b, "imposto": "6000.00"})]) == []
    # controles: outro mês, e duas linhas do mesmo documento
    assert len(await _v14([a, _so_o_mes(b, "2026-05")])) == 2
    c, d = _vias("30000.00", 1, 1)
    assert [x.situacao for x in await _v14([c, _so_o_mes(d)])] == ["pendente", "pendente"]
    # também com o outro documento entre elas
    (meio,) = map(_so_o_mes, _vias("30000.00", 2))
    assert len(await _v14([c, meio, {**_so_o_mes(d), "id": "D/fato/via3"}])) == 2


async def test_o_mes_so_passa_do_limite_se_os_pagamentos_verdadeiros_passam() -> None:
    """Sorteio: cada documento traz parte dos pagamentos, com o dia, só o mês ou sem data."""
    sorteio = Random(221)  # noqa: S311
    pendentes = 0
    for _ in range(400):
        verdade = [
            (sorteio.choice(["20000.00", "30000.00"]), f"2026-0{sorteio.randint(4, 5)}-{dia}")
            for dia in sorteio.sample(range(10, 29), sorteio.randint(1, 4))
        ]
        do_mes: dict[str, Decimal] = defaultdict(Decimal)
        for valor, data in verdade:
            do_mes[data[:7]] += Decimal(valor)
        acima = {mes for mes, total in do_mes.items() if total > 50000}
        completa = sorteio.random() < 0.5  # a declaração traz todos, com o dia
        fatos = []
        for doc in range(sorteio.randint(1, 4)):
            for n, (valor, data) in enumerate(verdade):
                lida = sorteio.choice([data, data, data[:7], None, "não leu"])
                if completa and doc == 0:
                    lida = data
                if lida != "não leu":
                    f = _lucro(f"{doc}-{n}", valor, documentos=[(doc, INFORME)] if doc else ())
                    so_mes = lida if lida != data else None
                    fatos.append({**f, "data": data if lida == data else None, "periodo": so_mes})
        achados = await _v14(sorteio.sample(fatos, len(fatos)))
        apontados = {mes for x in achados if x.situacao == "pendente"
                     for mes in do_mes if f"em {mes}" in x.explicacao}  # fmt: skip
        assert apontados == acima if completa else apontados <= acima, fatos
        pendentes += len(apontados)
    assert pendentes > 100  # o sorteio exercita a regra


async def test_o_mesmo_valor_para_outra_pessoa_ou_de_empresa_desconhecida_e_outro() -> None:
    a, b = _vias("60000.00", 1, 2)
    outros = [
        [a, {**b, "beneficiarios": ["pseudo-dependente"]}],
        _vias("60000.00", 1, 2, cnpj=None),
    ]
    for fatos in outros:
        achados = await _v14(fatos)
        assert [x.documentos for x in achados] == [(f"Documento:{_h(1)}",), (f"Documento:{_h(2)}",)]
    # sem o CNPJ, também não se somam
    c, d = _vias("30000.00", 1, 2, cnpj=None)
    assert await _v14([c, {**d, "data": "2026-04-28"}]) == []


async def test_dois_pagamentos_iguais_num_documento_e_repetidos_no_outro_sao_dois() -> None:
    vias = [{**f, "id": f"{f['id']}-{k}"} for k in (1, 2) for f in _vias("30000.00", 1, 2)]
    achados = {str(await _v14([*ordem])) for ordem in permutations(vias)}
    assert len(achados) == 1  # a ordem dos fatos não decide
    a, b = await _v14(vias)
    assert all("R$ 60.000,00" in x.explicacao for x in (a, b))
    citados = [{x.alvo, *(r for r in x.refs if r.startswith("FatoFiscal"))} for x in (a, b)]
    assert citados == [{f"FatoFiscal:{f['id']}" for f in vias}] * 2
    for so_um in vias:  # basta um dos documentos trazer os dois
        assert len(await _v14([f for f in vias if f != so_um])) == 2


async def test_a_retencao_de_um_pagamento_nao_passa_para_o_outro_igual() -> None:
    # dois pagamentos de R$ 30 mil no mês, um com retenção, nos dois documentos
    for a, b, c, d in permutations("abcd"):
        for so_mes in (False, True):  # o segundo documento traz o dia, ou só o mês
            um = [_lucro(a, "30000.00", imposto="3000.00"), _lucro(b, "30000.00", "2026-04-10")]
            outro = [_lucro(c, "30000.00", imposto="3000.00", documentos=[(2, INFORME)]),
                     _lucro(d, "30000.00", "2026-04-10", documentos=[(2, INFORME)])]  # fmt: skip
            (x,) = await _v14([*um, *(map(_so_o_mes, outro) if so_mes else outro)])
            assert (x.situacao, x.alvo) == (
                "pendente",
                f"FatoFiscal:D/fato/{b if so_mes else min(b, d)}",
            )
            # o do mês só traz o que tem retenção: é a mesma, e o outro continua sem
            (x,) = await _v14([*um, _so_o_mes(outro[0])])
            assert x.alvo == f"FatoFiscal:D/fato/{b}"
    # se só o documento do mês mostra a retenção, ela é do primeiro pagamento, e não a do menor id
    for a, b in permutations("ab"):
        dias = [_lucro(a, "30000.00", "2026-04-10"), _lucro(b, "30000.00", "2026-04-20")]
        do_mes = _lucro("c", "30000.00", imposto="3000.00", documentos=[(2, INFORME)])
        (x,) = await _v14([*dias, _so_o_mes(do_mes)])
        assert x.alvo == f"FatoFiscal:D/fato/{b}"


async def test_a_retencao_vale_de_qualquer_documento_do_pagamento() -> None:
    sem, com = _vias("60000.00", 1, 2)
    assert await _v14([sem, {**com, "imposto": "6000.00"}]) == []
    (a,) = await _v14([sem, {**com, "imposto": "2000.00"}])
    (v,) = a.valores
    assert (a.situacao, v.no_documento) == ("divergente", Decimal("2000.00"))
    assert v.ref_documento == f"Documento:{_h(2)}"  # o que mostra a retenção


@pytest.mark.parametrize(
    ("declarada", "no_informe", "do_informe"),
    [
        ("2000.00", "1000.00", False),
        ("2000.00", None, False),
        ("1000.00", "2000.00", True),
        (None, "2000.00", True),
        ("2000.00", "2000.00", True),  # nos dois: o documento, que o consultor pode abrir
    ],
)
async def test_a_referencia_da_retencao_e_a_leitura_de_onde_ela_saiu(
    declarada: str | None, no_informe: str | None, do_informe: bool
) -> None:
    # revisão do Coruja (#261, item 2): a declaração, sem documento, e o informe
    for chave in "az":  # antes ou depois do informe
        fatos = [_lucro(chave, "60000.00", imposto=declarada, documentos=()),
                 _lucro("m", "60000.00", imposto=no_informe)]  # fmt: skip
        for ordem in (fatos, fatos[::-1]):
            (a,) = await _v14(ordem)
            (v,) = a.valores
            assert (a.situacao, a.status_grafo1) == ("divergente", ("aprovado",))
            assert a.alvo == f"FatoFiscal:D/fato/{'m' if do_informe else chave}"
            assert v.no_documento == Decimal("2000.00")
            assert v.ref_documento == (f"Documento:{_h(1)}" if do_informe else a.alvo)
            assert a.documentos == (f"Documento:{_h(1)}",)  # citado nos dois casos


@pytest.mark.parametrize("status", [["proposto", "aprovado"], ["aprovado", "proposto"]])
@pytest.mark.parametrize("documentos", [(), [(1, INFORME)]])
async def test_so_a_retencao_que_depende_de_um_proposto_enfraquece_o_achado(
    documentos: Any, status: list[str]
) -> None:
    """Revisão do Coruja (#261, item 1). O pagamento está na declaração (ou num informe aprovado) e
    num documento em que só o vínculo, ou só o tipo, é proposto."""
    tipos = [*TIPOS, {"tipo": "TD-PROPOSTO", "status": status}]

    async def achado(retencao: str | None, no_proposto: str | None, chave: str) -> Any:
        fatos = [_lucro(chave, "60000.00", imposto=retencao, documentos=documentos),
                 _lucro("m", "60000.00", imposto=no_proposto,
                        documentos=[(2, "TD-PROPOSTO")])]  # fmt: skip
        (a,), (b,) = await _v14(fatos, tipos=tipos), await _v14(fatos[::-1], tipos=tipos)
        assert a == b
        assert f"Documento:{_h(2)}" in a.documentos  # sempre citado
        return a

    for chave in "az":  # antes ou depois do proposto
        for menor in (None, "1000.00"):  # só o proposto mostra os R$ 2 mil retidos
            a = await achado(menor, "2000.00", chave)
            assert (a.situacao, a.status_grafo1) == ("divergente", ("aprovado", "proposto"))
            assert "TipoDocumento:TD-PROPOSTO" in a.refs
            (v,) = a.valores
            assert (v.no_documento, v.ref_documento) == (
                Decimal("2000.00"), f"Documento:{_h(2)}"
            )  # fmt: skip
        # controles: o proposto repete a retenção, ou mostra menos
        for retencao, no_proposto in ((None, None), ("2000.00", "2000.00"), ("2000.00", "1000.00")):
            a = await achado(retencao, no_proposto, chave)
            assert a.status_grafo1 == ("aprovado",)
            assert "TipoDocumento:TD-PROPOSTO" not in a.refs
            assert a.alvo == f"FatoFiscal:D/fato/{chave}"
            fonte = f"Documento:{_h(1)}" if documentos else a.alvo
            assert [x.ref_documento for x in a.valores] == ([fonte] if retencao else [])
    # um fato lido também de um documento aprovado se sustenta nele, em qualquer ordem
    for proposto, aprovado in ((2, 1), (1, 2)):
        dos_dois = _lucro("m", "60000.00", imposto="2000.00",
                          documentos=sorted([(aprovado, INFORME), (proposto, "TD-PROPOSTO")]))  # fmt: skip
        (b,) = await _v14([dos_dois], tipos=tipos)
        assert (b.situacao, b.status_grafo1) == ("divergente", ("aprovado",))
        assert b.valores[0].ref_documento == f"Documento:{_h(aprovado)}"
    # sozinho, o proposto sustenta o pagamento dele e a soma do mês
    so_proposto = _lucro("m", "30000.00", documentos=[(2, "TD-PROPOSTO")])
    achados = await _v14([_lucro("a", "30000.00", "2026-04-28", documentos=documentos), so_proposto],
                         tipos=tipos)  # fmt: skip
    assert [x.status_grafo1 for x in achados] == [("aprovado", "proposto")] * 2
    # e duas linhas dele são dois pagamentos, mesmo que um também esteja no informe
    achados = await _v14([{**dos_dois, "id": "D/fato/a", "valor": "30000.00", "imposto": None},
                          {**so_proposto, "documentos": dos_dois["documentos"][:1]}],
                         tipos=tipos)  # fmt: skip
    assert [x.status_grafo1 for x in achados] == [("aprovado", "proposto")] * 2
    # se ele traz o dia do que o informe só diz o mês, é o mesmo pagamento
    assert await _v14([_so_o_mes(_lucro("i", "30000.00")), so_proposto], tipos=tipos) == []


@pytest.mark.parametrize("status", [["proposto", "aprovado"], ["aprovado", "proposto"]])
@pytest.mark.parametrize("retido", [None, "5000.00"])
@pytest.mark.parametrize("n_ata", [1, 3])  # antes ou depois do informe
async def test_a_ata_de_outra_empresa_nao_sustenta_o_que_so_o_informe_proposto_diz(
    n_ata: int, retido: str | None, status: list[str]
) -> None:
    """Segunda rodada do Coruja no #261: o lucro do CT-001 está ligado ao informe e à ata. Ela diz
    quem aprovou a distribuição, e não o pagamento nem a retenção."""
    tipos = [{"tipo": INFORME, "status": status}, {"tipo": ATA, "status": ["aprovado"] * 2}]
    atas = [_ata(n_ata, OMEGA)]
    informe = _lucro("m", "180000.00", imposto=retido,
                     documentos=sorted([(2, INFORME), (n_ata, ATA)]))  # fmt: skip
    situacao = "divergente" if retido else "pendente"

    (a,) = await _v14([informe], tipos=tipos, atas=atas)
    assert (a.situacao, a.status_grafo1) == (situacao, ("aprovado", "proposto"))
    assert a.refs == (f"TipoDocumento:{ATA}", f"TipoDocumento:{INFORME}")
    assert set(a.documentos) == {f"Documento:{_h(n)}" for n in (2, n_ata)}  # a ata segue citada
    assert [v.ref_documento for v in a.valores] == ([f"Documento:{_h(2)}"] if retido else [])
    # controles: a ata da própria empresa atende, e com tudo aprovado o achado é aprovado
    assert await _v14([informe], tipos=tipos, atas=[_ata(n_ata, BETA)]) == []
    (b,) = await _v14([informe], atas=atas)
    assert (b.situacao, b.status_grafo1) == (situacao, ("aprovado",))

    # o mesmo pagamento na declaração, que também aponta para a ata
    for chave in "az":
        declarado = _lucro(chave, "180000.00", imposto=retido, documentos=[(n_ata, ATA)])
        for ordem in ([informe, declarado], [declarado, informe]):
            (c,) = await _v14(ordem, tipos=tipos, atas=atas)  # o achado se sustenta sem o informe
            assert (c.alvo, c.status_grafo1) == (f"FatoFiscal:D/fato/{chave}", ("aprovado",))
            assert [v.ref_documento for v in c.valores] == ([c.alvo] if retido else [])
            (d,) = await _v14(ordem, atas=atas)  # aprovado, o informe é a fonte
            assert [v.ref_documento for v in d.valores] == (
                [f"Documento:{_h(2)}"] if retido else []
            )
        if retido:  # sem a retenção na declaração, a divergência depende do informe
            (e,) = await _v14([{**declarado, "imposto": None}, informe], tipos=tipos, atas=atas)
            assert (e.situacao, e.status_grafo1) == ("divergente", ("aprovado", "proposto"))


async def test_a_ata_em_comum_nao_separa_nem_junta_pagamentos() -> None:
    atas = [_ata(n, OMEGA) for n in (3, 4)]
    # o mesmo pagamento, na declaração e no informe, com a mesma ata ligada aos dois
    mesmo = [_lucro("d", "30000.00", documentos=[(3, ATA)]),
             _lucro("i", "30000.00", documentos=[(1, INFORME), (3, ATA)])]  # fmt: skip
    assert await _v14(mesmo, atas=atas) == []
    # duas linhas da declaração, cada uma com a sua ata, são dois pagamentos
    duas = [_lucro(c, "30000.00", documentos=[(n, ATA)]) for c, n in (("a", 3), ("b", 4))]
    assert [x.situacao for x in await _v14(duas, atas=atas)] == ["pendente", "pendente"]


async def test_o_achado_aprovado_nao_depende_de_proposto_nem_da_ata_de_outra_empresa() -> None:
    """A regra das duas rodadas do Coruja no #261, em sorteio. Rejeitados os tipos propostos, todo
    achado aprovado continua igual, com o mesmo alvo, total e retenção; e a ata de outra empresa,
    ligada aos fatos, só acrescenta um documento citado."""

    def conteudo(a: Any) -> tuple[str, ...]:
        return a.alvo, a.situacao, a.explicacao, str(a.valores), str(a.status_grafo1)

    # o caso mínimo: sem o de 15/04, que só o proposto traz, o do informe é o declarado em 20/04
    minimo = [_lucro("d", "30000.00", "2026-04-20", documentos=()),
              _so_o_mes(_lucro("i", "30000.00")),
              _lucro("p", "30000.00", documentos=[(2, "TD-PROPOSTO")])]  # fmt: skip
    casos = [(minimo, "aprovado", "proposto")]
    sorteio = Random(261)  # noqa: S311
    documentos = [(1, INFORME), (2, INFORME), (3, "TD-PROPOSTO"), (4, "TD-PROPOSTO"), (5, ATA)]
    for _ in range(1500):
        fatos = []
        for i in range(sorteio.randint(1, 4)):
            f = _lucro(str(i), sorteio.choice(["30000.00", "60000.00"]),
                       sorteio.choice(["2026-04-15", "2026-04-20"]),
                       imposto=sorteio.choice([None, "1000.00", "3000.00"]),
                       documentos=sorted(sorteio.sample(documentos, sorteio.randint(0, 3))))  # fmt: skip
            fatos.append(_so_o_mes(f) if sorteio.random() < 0.3 else f)
        casos.append((fatos, *sorteio.choices(["aprovado", "proposto"], k=2)))
    vistos: Counter[tuple[str, ...]] = Counter()
    for fatos, informe, outro in casos:
        tipos = [{"tipo": t, "status": ["aprovado", s]}
                 for t, s in ((INFORME, informe), ("TD-PROPOSTO", outro), (ATA, "aprovado"))]  # fmt: skip
        firmes = [x for x in tipos if "proposto" not in x["status"]]
        sem_ata = [{**f, "documentos": [d for d in f["documentos"] if d["tipo"] != ATA]}
                   for f in fatos]  # fmt: skip
        achados, so_firmes, neutros = [
            await _v14(fs, tipos=ts, atas=[_ata(5, OMEGA)])
            for fs, ts in ((fatos, tipos), (fatos, firmes), (sem_ata, tipos))
        ]
        assert [*map(conteudo, achados)] == [*map(conteudo, neutros)], (fatos, informe, outro)
        aprovados = {conteudo(a) for a in achados if a.status_grafo1 == ("aprovado",)}
        assert aprovados <= {*map(conteudo, so_firmes)}, (fatos, informe, outro)
        vistos.update(a.status_grafo1 for a in achados)
    assert min(vistos.values()) > 300  # o sorteio traz os dois
