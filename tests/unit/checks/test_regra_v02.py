"""V02 (#132): bens e aplicações sem documento de atualização, com o leitor falso."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

from irpf_ai.checks.verificador.contrato import REGRAS
from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR, TIPOS_DA_V04
from irpf_ai.checks.verificador.regras.v02 import CONSULTA, V02

DOSSIE = "SINT-CT-001"
ITEM = "SINT-CT-001/apartamento-sp"


def _linha(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "item": ITEM,
        "ano": 2026,
        "tipo_item": "TI-IMOVEL",
        "status_ti": "aprovado",
        "grupo": "G1",
        "condicao": None,
        "status_e": "aprovado",
        "tipo_documento": "TD-ESCRITURA",
        "status_td": "aprovado",
        "documentos": [{"hash": "a" * 64, "ano": 2026}],
    }
    return {**base, **kw}


class _Leitor:
    def __init__(self, linhas: list[dict[str, Any]]) -> None:
        self.linhas = linhas
        self.chamadas: list[tuple[str, Mapping[str, Any] | None]] = []

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        self.chamadas.append((cypher, params))
        return self.linhas


async def _avaliar(*linhas: dict[str, Any]) -> list[Any]:
    return await V02().avaliar(_Leitor(list(linhas)), DOSSIE)


def _imovel(tipo: str, documentos: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return _linha(tipo_documento=tipo, documentos=documentos or [])


async def test_grupo_com_um_documento_do_ano_esta_atendido() -> None:
    # G1 do imóvel aceita escritura, matrícula ou IPTU: basta um.
    linhas = (
        _imovel("TD-ESCRITURA"),
        _imovel("TD-IPTU", [{"hash": "c" * 64, "ano": 2026}]),
        _imovel("TD-MATRICULA"),
    )
    assert await _avaliar(*linhas) == []


async def test_sem_documento_do_grupo_e_pendente_com_os_tipos_aceitos() -> None:
    (a,) = await _avaliar(_imovel("TD-ESCRITURA"), _imovel("TD-IPTU"), _imovel("TD-MATRICULA"))

    assert (a.verificacao, a.situacao, a.alvo) == ("V02", "pendente", f"ItemPatrimonial:{ITEM}")
    assert a.refs == (
        "TipoItem:TI-IMOVEL",
        "TipoDocumento:TD-ESCRITURA",
        "TipoDocumento:TD-IPTU",
        "TipoDocumento:TD-MATRICULA",
    )
    assert a.documentos == ()
    assert a.status_grafo1 == ("aprovado",)
    assert "2026" in a.explicacao
    assert "G1" in a.explicacao


async def test_falta_um_dos_dois_grupos_da_divida() -> None:
    item = "SINT-CT-003/financiamento-casa"
    contrato = _linha(item=item, tipo_item="TI-DIVIDA-FINANCIAMENTO",
                      tipo_documento="TD-CONTRATO-FINANCIAMENTO")  # fmt: skip
    extrato = _linha(item=item, tipo_item="TI-DIVIDA-FINANCIAMENTO", grupo="G2",
                     tipo_documento="TD-EXTRATO-DIVIDA", documentos=[])  # fmt: skip

    (a,) = await _avaliar(contrato, extrato)

    assert a.situacao == "pendente"
    assert a.refs == ("TipoItem:TI-DIVIDA-FINANCIAMENTO", "TipoDocumento:TD-EXTRATO-DIVIDA")
    assert a.documentos == (f"Documento:{'a' * 64}",)  # o contrato recebido é citado


async def test_so_documento_de_outro_ano_e_inconclusivo_para_a_v11() -> None:
    (a,) = await _avaliar(_linha(documentos=[{"hash": "b" * 64, "ano": 2025}]))

    assert a.situacao == "inconclusivo"
    assert a.motivo == ("documento do tipo exigido só com outro ano-calendário: o período é da V11")
    assert a.documentos == (f"Documento:{'b' * 64}",)


async def test_documento_sem_ano_e_inconclusivo() -> None:
    (a,) = await _avaliar(_linha(documentos=[{"hash": "b" * 64, "ano": None}]))

    assert a.situacao == "inconclusivo"
    assert a.motivo == (
        "documento do tipo exigido sem ano-calendário: não dá para saber se é do ano"
    )


async def test_dossie_sem_ano_e_inconclusivo_em_cada_item() -> None:
    linhas = (
        _linha(ano=None, documentos=[{"hash": "b" * 64, "ano": 2026}]),
        _linha(ano=None, item="SINT-CT-001/conta", tipo_item="TI-CONTA-APLICACAO",
               tipo_documento="TD-INFORME-FINANCEIRO", documentos=[]),
    )  # fmt: skip

    achados = await _avaliar(*linhas)

    assert [(a.alvo, a.situacao) for a in achados] == [
        ("ItemPatrimonial:SINT-CT-001/apartamento-sp", "inconclusivo"),
        ("ItemPatrimonial:SINT-CT-001/conta", "inconclusivo"),
    ]
    assert {a.motivo for a in achados} == {
        "dossiê sem ano-calendário: a completude do ano não pode ser conferida"
    }


async def test_elemento_proposto_vai_no_status_para_o_motor_sinalizar() -> None:
    (a,) = await _avaliar(_linha(documentos=[], status_td="proposto"))
    assert a.status_grafo1 == ("aprovado", "proposto")


async def test_um_achado_por_item_em_ordem() -> None:
    outro = "SINT-CT-001/conta"
    achados = await _avaliar(
        _linha(item=outro, tipo_item="TI-CONTA-APLICACAO", tipo_documento="TD-INFORME-FINANCEIRO",
               documentos=[]),
        _linha(documentos=[]),
    )  # fmt: skip
    assert [a.alvo for a in achados] == [f"ItemPatrimonial:{ITEM}", f"ItemPatrimonial:{outro}"]


async def test_consulta_exclui_os_tipos_da_v04_e_as_condicionais() -> None:
    leitor = _Leitor([])
    await V02().avaliar(leitor, DOSSIE)

    ((cypher, params),) = leitor.chamadas
    assert cypher == CONSULTA
    assert params == {"dossie": DOSSIE, "declaracao_anterior": DECLARACAO_ANTERIOR}
    assert TIPOS_DA_V04 in CONSULTA
    assert "WHERE NOT i.tipo_codigo IN tipos_da_v04" in CONSULTA
    assert "e.condicao IS NULL" in CONSULTA
    assert "CONFRONTA]->(td:" not in CONSULTA  # sem filtrar pelo CONFRONTA da V02


def test_regra_registrada_pelo_pacote() -> None:
    import irpf_ai.checks.verificador.regras  # noqa: F401

    assert isinstance(REGRAS["V02"], V02)
