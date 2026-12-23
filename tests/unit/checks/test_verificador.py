"""Contrato das regras e motor do Verificador (#132), sem banco: leitor falso e regras de teste."""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar, LiteralString

import pytest
from pydantic import ValidationError

from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.contrato import (
    Achado,
    LeitorGrafo,
    Regra,
    ValorComparado,
    registrar,
)
from irpf_ai.checks.verificador.motor import (
    PROPOSTO,
    DossieInexistenteError,
    RegraInvalidaError,
    id_apontamento,
    rodar,
)

DOSSIE = "SINT-CT-001"
ITEM = "ItemPatrimonial:SINT-CT-001/apartamento-sp"


class Leitor:
    """Responde às duas consultas do motor; a regra de teste não lê nada."""

    def __init__(self, verificacoes: list[dict[str, Any]], *, dossie_existe: bool = True) -> None:
        self.verificacoes = verificacoes
        self.dossie_existe = dossie_existe
        self.chamadas: list[tuple[str, dict[str, Any]]] = []

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        self.chamadas.append((cypher, dict(params or {})))
        if cypher == consultas.DOSSIE:
            return [{"id": DOSSIE, "ano_calendario": 2026}] if self.dossie_existe else []
        if cypher == consultas.VERIFICACOES:
            return self.verificacoes
        raise AssertionError(cypher)


def _verificacao(
    codigo: str, status: str = "aprovado", base: tuple[str, ...] = ()
) -> dict[str, Any]:
    return {"codigo": codigo, "nome": f"Verificação {codigo}", "tipo": "completude",
            "status": status, "base_legal": list(base)}  # fmt: skip


def _achado(codigo: str = "V02", alvo: str = ITEM, **extra: Any) -> Achado:
    campos: dict[str, Any] = {
        "verificacao": codigo,
        "alvo": alvo,
        "situacao": "pendente",
        "explicacao": "Imóvel sem escritura nem matrícula.",
        "refs": ("TipoDocumento:TD-ESCRITURA",),
        "status_grafo1": ("aprovado",),
    }
    return Achado(**(campos | extra))


class _Regra:
    codigo: ClassVar[str] = "V02"
    versao: ClassVar[str] = "v02-teste.1"

    def __init__(self, achados: list[Achado]) -> None:
        self.achados = achados

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        assert dossie == DOSSIE  # só o id do dossiê, nunca CPF
        return self.achados


def _regras(*achados: Achado) -> dict[str, Regra]:
    return {"V02": _Regra(list(achados))}


# --------------------------------------------------------------------------- contrato


def test_valor_comparado_calcula_diferenca_e_confere_em_codigo() -> None:
    valor = ValorComparado(
        campo="saldo", unidade="BRL", declarado=Decimal("78150.40"),
        no_documento=Decimal("81234.56"), tolerancia=Decimal("0.01"),
        ref_declarado="Saldo:declarado", ref_documento="Saldo:informe",
    )  # fmt: skip

    assert valor.diferenca == Decimal("3084.16")
    assert valor.confere is False
    assert valor.model_dump()["diferenca"] == Decimal("3084.16")
    dentro = valor.model_copy(update={"no_documento": Decimal("78150.41")})
    assert dentro.confere is True


@pytest.mark.parametrize(
    "extra",
    [
        {"situacao": "inconclusivo"},  # inconclusivo sem motivo
        {"motivo": "extração em revisão"},  # motivo fora do inconclusivo
        {"alvo": "sem-label"},
        {"documentos": ("TipoDocumento:TD-ESCRITURA",)},  # documentos só leva Documento:
        {"refs": ("nao e ref",)},
        {"verificacao": "2"},
    ],
)
def test_achado_fora_do_contrato_e_recusado(extra: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _achado(**extra)


def test_registrar_exige_codigo_e_versao_e_nao_repete() -> None:
    class SemVersao:
        codigo: ClassVar[str] = "V98"
        versao: ClassVar[str] = ""

        async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
            return []

    with pytest.raises(ValueError, match="sem codigo"):
        registrar(SemVersao)

    class Boa(SemVersao):
        versao: ClassVar[str] = "v98.1"

    try:
        registrar(Boa)
        with pytest.raises(ValueError, match="já há regra"):
            registrar(Boa)
    finally:
        from irpf_ai.checks.verificador.contrato import REGRAS

        REGRAS.pop("V98", None)


# --------------------------------------------------------------------------- motor


async def test_aprovado_vira_apontamento_com_id_estavel_e_base_legal() -> None:
    leitor = Leitor(
        [_verificacao("V02", base=("Dispositivo:lei-9250-art-25",)), _verificacao("V03")]
    )

    relatorio = await rodar(leitor, DOSSIE, regras=_regras(_achado()))

    assert [r.achado.alvo for r in relatorio.apontamentos] == [ITEM]
    apontamento = relatorio.apontamentos[0]
    assert apontamento.id == id_apontamento(DOSSIE, "V02", ITEM)
    assert apontamento.base_legal == ("Dispositivo:lei-9250-art-25",)
    assert apontamento.versao_regra == "v02-teste.1"
    assert relatorio.sinalizados == relatorio.inconclusivos == ()
    implementadas = {v.codigo: v.implementada for v in relatorio.verificacoes}
    assert implementadas == {"V02": True, "V03": False}  # V03 sem regra: não implementada
    assert relatorio.avaliadas == ("V02",)
    assert leitor.chamadas[1][1] == {"ano": 2026}  # base legal vigente no ano do dossiê


@pytest.mark.parametrize(
    ("status_verificacao", "status_grafo1"),
    [("proposto", ("aprovado",)), ("aprovado", ("aprovado", "proposto"))],
    ids=["verificacao-proposta", "exigencia-proposta"],
)
async def test_proposto_sai_sinalizado_e_nao_vira_pendencia(
    status_verificacao: str, status_grafo1: tuple[str, ...]
) -> None:
    leitor = Leitor([_verificacao("V02", status=status_verificacao)])

    relatorio = await rodar(leitor, DOSSIE, regras=_regras(_achado(status_grafo1=status_grafo1)))

    assert relatorio.apontamentos == ()
    assert [r.sinalizacoes for r in relatorio.sinalizados] == [(PROPOSTO,)]


async def test_inconclusivo_aparece_com_motivo_e_nunca_vira_pendencia() -> None:
    achado = _achado(situacao="inconclusivo", motivo="extração do documento em revisão")

    relatorio = await rodar(Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado))

    assert relatorio.apontamentos == relatorio.sinalizados == ()
    assert [r.achado.motivo for r in relatorio.inconclusivos] == [
        "extração do documento em revisão"
    ]


@pytest.mark.parametrize(
    "achados",
    [[_achado(codigo="V03")], [_achado(), _achado()]],
    ids=["outro-codigo", "alvo-repetido"],
)
async def test_regra_fora_do_contrato_para_o_motor(achados: list[Achado]) -> None:
    with pytest.raises(RegraInvalidaError):
        await rodar(Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(*achados))


async def test_dossie_inexistente() -> None:
    with pytest.raises(DossieInexistenteError):
        await rodar(Leitor([], dossie_existe=False), DOSSIE, regras=_regras())


def test_id_do_apontamento_depende_de_dossie_verificacao_e_alvo() -> None:
    ids = {
        id_apontamento(DOSSIE, "V02", ITEM),
        id_apontamento("SINT-CT-002", "V02", ITEM),
        id_apontamento(DOSSIE, "V04", ITEM),
        id_apontamento(DOSSIE, "V02", ITEM + "x"),
    }
    assert len(ids) == 4
    assert id_apontamento(DOSSIE, "V02", ITEM) == id_apontamento(DOSSIE, "V02", ITEM)
