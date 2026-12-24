"""V14 (#132): lucros acima de R$ 50 mil no mês sem retenção nem ata. Leitor falso, SINTÉTICO."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from irpf_ai.checks.verificador.regras.v14 import ATA, CONSULTA, INFORME, MOTIVO_SEM_MES, V14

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
           documentos: Any = ((1, INFORME),)) -> dict[str, Any]:  # fmt: skip
    return {"id": f"D/fato/{chave}", "valor": valor, "imposto": imposto, "data": data,
            "periodo": None, "cnpjs": [cnpj] if cnpj else [],
            "beneficiarios": [beneficiario] if beneficiario else [],
            "documentos": [{"hash": _h(n), "tipo": t} for n, t in documentos]}  # fmt: skip


async def _v14(fatos: list[Any], **kw: Any) -> list[Any]:
    return await V14().avaliar(_Leitor(fatos, **kw), "D")


async def test_acima_do_limite_sem_retencao_nem_ata_e_pendente() -> None:
    # o caso do gabarito (CT-006): um pagamento de R$ 720 mil num mês, sem retenção nem ata
    (a,) = await _v14([_lucro("lucros", "720000.00")])
    assert (a.verificacao, a.alvo, a.situacao) == ("V14", "FatoFiscal:D/fato/lucros", "pendente")
    assert "R$ 720000.00" in a.explicacao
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
    assert all(a.situacao == "pendente" and "R$ 55000.00" in a.explicacao for a in achados)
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
    # a retenção é sobre o total do mês, somada entre os pagamentos
    pagos = [_lucro("p1", "40000.00", imposto="4000.00"), _lucro("p2", "40000.00")]
    assert {a.situacao for a in await _v14(pagos)} == {"divergente"}


async def test_ata_da_mesma_empresa_atende_e_a_de_outra_nao() -> None:
    com_ata = _lucro("l", "180000.00", documentos=[(1, INFORME), (2, ATA)])
    assert await _v14([com_ata]) == []  # a ata de onde o fato saiu (o controle do CT-001)
    pela_pj = [{"hash": _h(3), "cnpjs": [BETA]}]
    assert await _v14([_lucro("l", "180000.00")], atas=pela_pj) == []
    de_outra = [{"hash": _h(3), "cnpjs": [OMEGA]}]
    (a,) = await _v14([_lucro("l", "180000.00")], atas=de_outra)
    assert a.situacao == "pendente"


async def test_sem_confronta_da_ata_so_a_retencao_atende() -> None:
    so_informe = [{"tipo": INFORME, "status": ["aprovado", "aprovado"]}]
    com_ata = _lucro("l", "180000.00", documentos=[(1, INFORME), (2, ATA)])
    (a,) = await _v14([com_ata], tipos=so_informe)
    assert a.refs == (f"TipoDocumento:{INFORME}",)
    proposto = [{"tipo": INFORME, "status": ["proposto", "aprovado"]}]
    (b,) = await _v14([_lucro("l", "180000.00")], tipos=proposto)
    assert b.status_grafo1 == ("proposto",)


async def test_sem_mes_sozinho_acima_e_sujeito_e_o_que_so_passaria_somado_e_inconclusivo() -> None:
    (a,) = await _v14([_lucro("grande", "720000.00", data=None)])
    assert (a.situacao, "sem mês informado" in a.explicacao) == ("pendente", True)
    # sem mês, 30 mil, com outro pagamento de 30 mil da mesma empresa num mês conhecido
    pagos = [_lucro("abr", "30000.00"), _lucro("solto", "30000.00", data=None)]
    achados = {a.alvo: a for a in await _v14(pagos)}
    assert set(achados) == {"FatoFiscal:D/fato/abr", "FatoFiscal:D/fato/solto"}
    assert {(a.situacao, a.motivo) for a in achados.values()} == {("inconclusivo", MOTIVO_SEM_MES)}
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
