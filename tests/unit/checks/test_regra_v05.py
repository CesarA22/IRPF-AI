"""V05 (#132): ganho de capital e renda variável sem apuração. Leitor falso, dados SINTÉTICOS."""

from __future__ import annotations

from typing import Any

import pytest

from irpf_ai.checks.verificador.regras.v05 import CONSULTA, GCAP, MOTIVO, NOTA, V05

DARF = "TD-DARF"
TIPOS = [{"tipo": t, "status": ["aprovado", "aprovado"]} for t in (DARF, GCAP, NOTA)]


def _h(n: int) -> str:
    return str(n) * 64


class _Leitor:
    def __init__(self, fatos: list[Any], documentos: list[Any] | None = None,
                 tipos: list[Any] | None = None, vazio: bool = False) -> None:  # fmt: skip
        self.linha = {"codigos": ["4600", "6015"], "tipos": TIPOS if tipos is None else tipos,
                      "fatos": fatos, "documentos": documentos or []}  # fmt: skip
        self.vazio = vazio
        self.chamadas: list[Any] = []

    async def read(self, cypher: str, params: Any = None, **_: Any) -> list[Any]:
        assert cypher == CONSULTA
        self.chamadas.append(params)
        return [] if self.vazio else [self.linha]


def _fato(chave: str, natureza: str = "imposto_pago_darf", codigo: str | None = None,
          imposto: str | None = None, valor: str = "1000.00",
          proprios: list[tuple[int, str]] = ()) -> dict[str, Any]:  # type: ignore[assignment]  # fmt: skip
    return {"id": f"D/fato/{chave}", "natureza": natureza, "codigo": codigo, "imposto": imposto,
            "valor": valor, "proprios": [{"hash": _h(n), "tipo": t} for n, t in proprios]}  # fmt: skip


def _doc(n: int, tipo: str, donos: list[str] = ()) -> dict[str, Any]:  # type: ignore[assignment]
    return {"hash": _h(n), "tipo": tipo, "donos": [f"D/fato/{d}" for d in donos]}


async def _v05(fatos: list[Any], documentos: list[Any] | None = None, **kw: Any) -> list[Any]:
    return await V05().avaliar(_Leitor(fatos, documentos, **kw), "D")


async def test_ganho_sem_gcap_e_sem_darf_vira_um_achado_so_com_os_dois() -> None:
    # o caso do gabarito (CT-008): duas supressões no mesmo alvo, um achado; o DARF 6015 do
    # dossiê (com nota de corretagem) não atende o ganho nem é apontado
    ganho = _fato("ganho", natureza="ganho_capital", imposto="28500.00", valor="190000.00")
    rv = _fato("rv", codigo="6015", valor="4380.00", proprios=[(1, DARF), (2, NOTA)])
    docs = [_doc(1, DARF, ["rv"]), _doc(2, NOTA, ["rv"])]
    (a,) = await _v05([ganho, rv], docs)
    assert (a.verificacao, a.alvo, a.situacao, a.motivo) == (
        "V05", "FatoFiscal:D/fato/ganho", "pendente", None
    )  # fmt: skip
    assert a.refs == (f"TipoDocumento:{DARF}", f"TipoDocumento:{GCAP}")
    assert f"falta {GCAP}; {DARF}" in a.explicacao
    assert a.documentos == ()
    assert a.status_grafo1 == ("aprovado",)


async def test_ganho_sem_imposto_so_precisa_do_gcap() -> None:
    for imposto in (None, "0.00"):
        (a,) = await _v05([_fato("g", natureza="ganho_capital", imposto=imposto)])
        assert a.refs == (f"TipoDocumento:{GCAP}",)
    com_gcap = _fato("g", natureza="ganho_capital", imposto="0", proprios=[(3, GCAP)])
    assert await _v05([com_gcap]) == []


async def test_darf_6015_com_nota_ou_gcap_confere_e_sem_nenhum_e_pendente() -> None:
    assert await _v05([_fato("rv", codigo="6015", proprios=[(1, DARF), (2, NOTA)])]) == []
    assert await _v05([_fato("rv", codigo="6015", proprios=[(1, DARF), (3, GCAP)])]) == []
    (a,) = await _v05([_fato("rv", codigo="6015", proprios=[(1, DARF)])])
    assert a.situacao == "pendente"
    assert f"falta {NOTA} ou {GCAP}" in a.explicacao
    assert "do DARF de código 6015" in a.explicacao
    assert a.documentos == (f"Documento:{_h(1)}",)  # o próprio DARF, citado


async def test_ganho_e_darf_4600_do_mesmo_imposto_se_atendem() -> None:
    ganho = _fato("g", natureza="ganho_capital", imposto="1500.00", proprios=[(3, GCAP)])
    darf = _fato("d", codigo="4600", valor="1500.01", proprios=[(1, DARF)])
    docs = [_doc(3, GCAP, ["g"]), _doc(1, DARF, ["d"])]
    assert await _v05([ganho, darf], docs) == []


async def test_ganho_e_darf_4600_de_valores_diferentes_ficam_inconclusivos() -> None:
    # valores diferentes (> 1 centavo): não se sabe se é o mesmo imposto, e ligar seria chute
    ganho = _fato("g", natureza="ganho_capital", imposto="1500.00", proprios=[(3, GCAP)])
    darf = _fato("d", codigo="4600", valor="1499.98", proprios=[(1, DARF)])
    docs = [_doc(3, GCAP, ["g"]), _doc(1, DARF, ["d"])]
    achados = {a.alvo: a for a in await _v05([ganho, darf], docs)}
    assert {a.situacao for a in achados.values()} == {"inconclusivo"}
    assert achados["FatoFiscal:D/fato/g"].motivo == MOTIVO
    assert f"Documento:{_h(1)}" in achados["FatoFiscal:D/fato/g"].documentos  # o candidato
    assert f"Documento:{_h(3)}" in achados["FatoFiscal:D/fato/d"].documentos


async def test_documento_solto_do_tipo_deixa_inconclusivo_e_o_de_outro_fato_nao_conta() -> None:
    darf = _fato("d", codigo="4600", proprios=[(1, DARF)])
    (a,) = await _v05([darf], [_doc(1, DARF, ["d"]), _doc(4, GCAP)])  # GCAP sem fato
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO)
    assert a.documentos == (f"Documento:{_h(1)}", f"Documento:{_h(4)}")
    # a nota de corretagem de OUTRO DARF 6015 é dele: este fica pendente
    rv1 = _fato("rv1", codigo="6015", proprios=[(1, DARF), (2, NOTA)])
    rv2 = _fato("rv2", codigo="6015", proprios=[(5, DARF)])
    docs = [_doc(1, DARF, ["rv1"]), _doc(2, NOTA, ["rv1"]), _doc(5, DARF, ["rv2"])]
    (b,) = await _v05([rv1, rv2], docs)
    assert (b.alvo, b.situacao) == ("FatoFiscal:D/fato/rv2", "pendente")


async def test_pendente_e_inconclusivo_no_mesmo_fato_fica_pendente_e_cita_os_dois() -> None:
    ganho = _fato("g", natureza="ganho_capital", imposto="900.00")
    (a,) = await _v05([ganho], [_doc(4, GCAP)])  # GCAP solto; DARF nenhum
    assert (a.situacao, a.motivo) == ("pendente", None)
    assert f"falta {DARF}" in a.explicacao
    assert f"documento de {GCAP} que pode ser deste fato" in a.explicacao


async def test_darf_de_outro_codigo_nunca_atende_o_ganho() -> None:
    ganho = _fato("g", natureza="ganho_capital", imposto="900.00", proprios=[(3, GCAP)])
    # o DARF 0190 (fora dos códigos da V05, nem entra nos fatos) é dono do TD-DARF
    (a,) = await _v05([ganho], [_doc(3, GCAP, ["g"]), _doc(1, DARF, ["o"])])
    assert (a.situacao, a.refs) == ("pendente", (f"TipoDocumento:{DARF}",))


async def test_tipo_sem_confronta_nao_e_cobrado_e_proposto_vai_no_status() -> None:
    so_darf = [{"tipo": DARF, "status": ["aprovado", "aprovado"]}]
    ganho = _fato("g", natureza="ganho_capital", imposto="900.00")
    (a,) = await _v05([ganho], tipos=so_darf)  # sem CONFRONTA para o GCAP: só o DARF
    assert a.refs == (f"TipoDocumento:{DARF}",)
    proposto = [{"tipo": GCAP, "status": ["proposto", "aprovado"]}]
    (b,) = await _v05([_fato("d", codigo="4600")], tipos=proposto)
    assert b.status_grafo1 == ("proposto",)
    assert await _v05([_fato("rv", codigo="6015")], tipos=[]) == []  # nada cobrado


async def test_v05_rejeitada_ou_dossie_inexistente_nao_aponta() -> None:
    leitor = _Leitor([_fato("d", codigo="4600")], vazio=True)
    assert await V05().avaliar(leitor, "D") == []
    (params,) = leitor.chamadas
    assert params["dossie"] == "D"
    assert set(params["tipos_apoio"]) == {DARF, GCAP, NOTA}


@pytest.mark.parametrize("bruto", ["abc", "", None])
async def test_imposto_ilegivel_nao_exige_o_darf(bruto: Any) -> None:
    (a,) = await _v05([_fato("g", natureza="ganho_capital", imposto=bruto)])
    assert a.refs == (f"TipoDocumento:{GCAP}",)
