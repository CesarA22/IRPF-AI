"""V04 (#132): participações e custódia sem suporte, com o leitor falso."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

import pytest

from irpf_ai.checks.verificador.contrato import REGRAS
from irpf_ai.checks.verificador.motor import rodar
from irpf_ai.checks.verificador.regras.v04 import CONDICOES, V04

ITEM = "SINT-CT-001/quotas-beta"
SOCIETARIA = "houve alteração societária no ano"


def _linha(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "item": ITEM,
        "ano": 2026,
        "status_ancora": ["aprovado"],
        "tipo_item": "TI-PARTICIPACAO-SOCIETARIA",
        "status_ti": "aprovado",
        "grupo": "G1",
        "condicao": None,
        "status_e": "aprovado",
        "tipo_documento": "TD-BALANCO-PARTICIPACAO",
        "status_td": "aprovado",
        "documentos": [{"hash": "a" * 64, "ano": 2026}],
        "movimentos": [],
    }
    return {**base, **kw}


def _societaria(**kw: Any) -> dict[str, Any]:
    return _linha(grupo="G2", condicao=SOCIETARIA, tipo_documento="TD-ATO-SOCIETARIO", **kw)


class _Leitor:
    def __init__(self, linhas: list[dict[str, Any]]) -> None:
        self.linhas = linhas
        self.params: list[Mapping[str, Any] | None] = []

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        self.params.append(params)
        return self.linhas


async def _avaliar(*linhas: dict[str, Any]) -> list[Any]:
    return await V04().avaliar(_Leitor(list(linhas)), "SINT-CT-001")


async def test_com_suporte_do_ano_nao_ha_achado() -> None:
    assert await _avaliar(_linha()) == []


async def test_sem_documento_do_grupo_e_pendente_com_as_refs() -> None:
    (a,) = await _avaliar(_linha(documentos=[]))
    assert (a.situacao, a.alvo) == ("pendente", f"ItemPatrimonial:{ITEM}")
    assert a.refs == (
        "TipoItem:TI-PARTICIPACAO-SOCIETARIA",
        "TipoDocumento:TD-BALANCO-PARTICIPACAO",
    )
    assert a.documentos == ()
    assert a.status_grafo1 == ("aprovado",)


async def test_exigencia_condicional_so_com_o_movimento_do_ano() -> None:
    sem_ato: dict[str, Any] = {"documentos": []}
    # sem aumento de capital no ano: o ato societário não é exigido
    assert await _avaliar(_linha(), _societaria(**sem_ato)) == []
    movimentos = [{"id": f"{ITEM}/movimento/1", "tipo": "aumento_capital"}]
    (a,) = await _avaliar(
        _linha(movimentos=movimentos), _societaria(movimentos=movimentos, **sem_ato)
    )
    assert a.situacao == "pendente"
    assert "TipoDocumento:TD-ATO-SOCIETARIO" in a.refs
    assert "TipoDocumento:TD-BALANCO-PARTICIPACAO" not in a.refs  # o balanço veio
    assert a.documentos == (f"Documento:{'a' * 64}",)
    assert SOCIETARIA in a.explicacao
    assert f"Movimento:{ITEM}/movimento/1" in a.refs  # o movimento que aciona a exigência


async def test_so_documento_de_outro_ano_e_inconclusivo_para_a_v11() -> None:
    (a,) = await _avaliar(_linha(documentos=[{"hash": "b" * 64, "ano": 2025}]))
    assert a.situacao == "inconclusivo"
    assert a.motivo is not None
    assert "V11" in a.motivo


async def test_falta_de_um_grupo_vence_o_outro_ano_de_outro() -> None:
    (a,) = await _avaliar(
        _linha(documentos=[{"hash": "b" * 64, "ano": 2025}]),
        _linha(
            item=ITEM,
            grupo="G3",
            tipo_documento="TD-POSICAO-CUSTODIA",
            documentos=[],
        ),
    )
    assert a.situacao == "pendente"
    assert a.refs == ("TipoItem:TI-PARTICIPACAO-SOCIETARIA", "TipoDocumento:TD-POSICAO-CUSTODIA")


async def test_elemento_proposto_vai_no_status_para_o_motor_sinalizar() -> None:
    (a,) = await _avaliar(_linha(documentos=[], status_e="proposto"))
    assert a.status_grafo1 == ("aprovado", "proposto")


async def test_a_consulta_recebe_so_as_condicoes_que_a_v04_avalia() -> None:
    leitor = _Leitor([])
    await V04().avaliar(leitor, "SINT-CT-001")
    (params,) = leitor.params
    assert params is not None
    assert params["condicoes"] == sorted(CONDICOES)
    assert params["dossie"] == "SINT-CT-001"


def test_regra_registrada_pelo_pacote() -> None:
    import irpf_ai.checks.verificador.regras  # noqa: F401

    assert isinstance(REGRAS["V04"], V04)


@pytest.mark.parametrize("status", ["aprovado", "proposto"])
async def test_motor_separa_apontamento_e_sinalizado(status: str) -> None:
    class _LeitorMotor(_Leitor):
        async def read(
            self,
            cypher: LiteralString,
            params: Mapping[str, Any] | None = None,
            *,
            timeout_s: float | None = None,
        ) -> list[Any]:
            if "RETURN d.id AS id" in cypher:
                return [{"id": "SINT-CT-001", "ano_calendario": 2026}]
            if "MATCH (v:Verificacao" in cypher:
                return [{"codigo": "V04", "nome": "x", "tipo": "completude", "status": status,
                         "base_legal": [], "ano_inicio": None, "ano_fim": None}]  # fmt: skip
            return self.linhas

    async def aprovado(_leitor: Any, refs: list[str], _timeout_s: float) -> Mapping[str, str]:
        return dict.fromkeys(refs, "aprovado")  # o status do Grafo 1 resolvido pelo motor

    relatorio = await rodar(
        _LeitorMotor([_linha(documentos=[])]),
        "SINT-CT-001",
        regras={"V04": V04()},
        resolver=aprovado,
    )
    destino = relatorio.apontamentos if status == "aprovado" else relatorio.sinalizados
    assert [r.achado.alvo for r in destino] == [f"ItemPatrimonial:{ITEM}"]


async def test_dossie_sem_ano_e_inconclusivo_mesmo_com_documento_sem_ano() -> None:
    # None == None não pode virar suporte, nem desligar a condição societária
    movimentos = [{"id": f"{ITEM}/movimento/1", "tipo": "aumento_capital"}]
    (a,) = await _avaliar(
        _linha(ano=None, documentos=[{"hash": "a" * 64, "ano": None}], movimentos=movimentos),
        _societaria(ano=None, documentos=[], movimentos=movimentos),
    )
    assert a.situacao == "inconclusivo"
    assert a.motivo is not None
    assert "sem ano-calendário" in a.motivo


async def test_documento_sem_ano_nao_e_suporte_nem_outro_ano() -> None:
    (a,) = await _avaliar(_linha(documentos=[{"hash": "c" * 64, "ano": None}]))
    assert a.situacao == "inconclusivo"
    assert a.motivo is not None
    assert "sem ano-calendário" in a.motivo
    assert "V11" not in a.motivo
    assert a.documentos == (f"Documento:{'c' * 64}",)


async def test_status_so_do_que_sustenta_o_achado() -> None:
    # exigência proposta num grupo atendido não sinaliza a pendência de outro grupo
    movimentos = [{"id": f"{ITEM}/movimento/1", "tipo": "aumento_capital"}]
    (a,) = await _avaliar(
        _linha(status_e="proposto", movimentos=movimentos),
        _societaria(documentos=[], movimentos=movimentos),
    )
    assert a.status_grafo1 == ("aprovado",)
    # a âncora da partição sustenta todo achado do item
    (b,) = await _avaliar(_linha(documentos=[], status_ancora=["aprovado", "proposto"]))
    assert b.status_grafo1 == ("aprovado", "proposto")


async def test_outro_ano_e_sem_ano_no_mesmo_grupo_dizem_os_dois() -> None:
    (a,) = await _avaliar(
        _linha(documentos=[{"hash": "b" * 64, "ano": 2025}, {"hash": "c" * 64, "ano": None}])
    )
    assert a.situacao == "inconclusivo"
    assert a.motivo is not None
    assert "outro ano-calendário ou sem ano" in a.motivo
    assert a.documentos == (f"Documento:{'b' * 64}", f"Documento:{'c' * 64}")
