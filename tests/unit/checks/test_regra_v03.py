"""V03 (#132): DARFs sem comprovante, com o leitor falso (contrato do ADR 0010)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

from irpf_ai.checks.verificador.regras.v03 import V03

RELACAO = "r" * 64


def _esperado(n: int, **kw: Any) -> dict[str, Any]:
    base = {"id": f"D/documento/rel/linha-{n:02d}", "codigo": "0190", "periodo": "2026-05",
            "valor": "1830.0", "data": "2026-06-30", "relacao": RELACAO}  # fmt: skip
    return {**base, **kw}


def _comprovante(n: int, **kw: Any) -> dict[str, Any]:
    base = {"id": f"D/fato/darf-{n}", "codigo": "0190", "periodo": "2026-05", "valor": "1830.00",
            "data": "2026-06-30", "tipo": "TD-DARF", "hash": f"{n}" * 64}  # fmt: skip
    return {**base, **kw}


class _Leitor:
    def __init__(
        self,
        esperados: list[dict[str, Any]],
        recebidos: list[dict[str, Any]],
        *,
        codigos: tuple[str, ...] = ("0190", "0246", "4600", "6015"),
        status: tuple[str, str] = ("aprovado", "aprovado"),
    ) -> None:
        self.linha = {
            "codigos": list(codigos),
            "confrontados": [{"tipo": "TD-DARF", "status": list(status)}],
            "esperados": esperados,
            "recebidos": recebidos,
        }

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        return [self.linha]


async def _avaliar(esperados: list[Any], recebidos: list[Any], **kw: Any) -> list[Any]:
    return await V03().avaliar(_Leitor(esperados, recebidos, **kw), "D")


async def test_linha_com_comprovante_nao_tem_achado() -> None:
    assert await _avaliar([_esperado(1)], [_comprovante(1)]) == []


async def test_linha_sem_comprovante_e_pendente() -> None:
    (a,) = await _avaliar([_esperado(1)], [])
    assert (a.situacao, a.alvo) == ("pendente", "FatoFiscal:D/documento/rel/linha-01")
    assert a.documentos == (f"Documento:{RELACAO}",)
    assert a.refs == ("TipoDocumento:TD-DARF",)
    assert a.status_grafo1 == ("aprovado",)


async def test_valor_periodo_ou_codigo_diferente_nao_casa() -> None:
    for diferente in ({"valor": "1830.02"}, {"periodo": "2026-06"}, {"codigo": "0246"}):
        (a,) = await _avaliar([_esperado(1)], [_comprovante(1, **diferente)])
        assert a.situacao == "pendente", diferente
    # um centavo de tolerância, em Decimal
    assert await _avaliar([_esperado(1)], [_comprovante(1, valor="1830.01")]) == []


async def test_pago_duas_vezes_a_guia_sem_comprovante_e_pendente() -> None:
    # SINT-CT-008: duas linhas, datas diferentes, um comprovante com a data da primeira
    linhas = [_esperado(1), _esperado(2, data="2026-04-10")]
    (a,) = await _avaliar(linhas, [_comprovante(1)])
    assert (a.situacao, a.alvo) == ("pendente", "FatoFiscal:D/documento/rel/linha-02")


async def test_linhas_iguais_inclusive_na_data_com_um_comprovante_sao_inconclusivas() -> None:
    # SINT-CT-004: não dá para saber de qual linha é o comprovante
    achados = await _avaliar([_esperado(1), _esperado(2)], [_comprovante(1)])
    assert [a.situacao for a in achados] == ["inconclusivo", "inconclusivo"]
    assert all(a.motivo for a in achados)
    assert all("FatoFiscal:D/fato/darf-1" in a.refs for a in achados)
    assert all(f"Documento:{'1' * 64}" in a.documentos for a in achados)


async def test_linhas_iguais_com_um_comprovante_para_cada_casam() -> None:
    assert await _avaliar([_esperado(1), _esperado(2)], [_comprovante(1), _comprovante(2)]) == []


async def test_codigo_fora_da_v03_nao_e_esperado() -> None:
    assert await _avaliar([_esperado(1, codigo="0211")], []) == []
    assert await _avaliar([_esperado(1)], [], codigos=("4600",)) == []


async def test_comprovante_de_tipo_fora_do_confronta_nao_conta() -> None:
    (a,) = await _avaliar([_esperado(1)], [_comprovante(1, tipo="TD-RELACAO-DARFS")])
    assert a.situacao == "pendente"


async def test_linha_sem_valor_e_inconclusiva() -> None:
    (a,) = await _avaliar([_esperado(1, valor=None)], [_comprovante(1)])
    assert a.situacao == "inconclusivo"
    assert a.motivo is not None


async def test_confronta_proposto_vai_no_status() -> None:
    (a,) = await _avaliar([_esperado(1)], [], status=("proposto", "aprovado"))
    assert a.status_grafo1 == ("aprovado", "proposto")


async def test_sem_v03_no_grafo_nao_ha_achado() -> None:
    class _Vazio(_Leitor):
        async def read(self, *_: Any, **__: Any) -> list[Any]:
            return []

    assert await V03().avaliar(_Vazio([], []), "D") == []
