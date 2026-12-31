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

    def __init__(
        self,
        verificacoes: list[dict[str, Any]],
        *,
        dossie_existe: bool = True,
        ano: object = 2026,
        documentos_carregados: bool = True,
    ) -> None:
        self.verificacoes = verificacoes
        self.dossie_existe = dossie_existe
        self.ano = ano
        self.documentos_carregados = documentos_carregados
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
            linha = {"id": DOSSIE, "ano_calendario": self.ano,
                     "documentos_carregados": self.documentos_carregados}  # fmt: skip
            return [linha] if self.dossie_existe else []
        if cypher == consultas.VERIFICACOES:
            return self.verificacoes
        raise AssertionError(cypher)


def _verificacao(
    codigo: str,
    status: str = "aprovado",
    base: tuple[str, ...] = (),
    inicio: int | None = None,
    fim: int | None = None,
    tipo: str = "completude",
) -> dict[str, Any]:
    return {"codigo": codigo, "nome": f"Verificação {codigo}", "tipo": tipo,
            "status": status, "base_legal": list(base), "ano_inicio": inicio, "ano_fim": fim}  # fmt: skip


def _resolver(status: Mapping[str, str]) -> Any:
    """Resolvedor falso: o status de cada ref do Grafo 1; ref fora do mapa não existe."""

    async def resolver(leitor: LeitorGrafo, refs: list[str], timeout_s: float) -> Mapping[str, str]:
        return {r: status[r] for r in refs if r in status}

    return resolver


APROVADOS = _resolver({"TipoDocumento:TD-ESCRITURA": "aprovado"})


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

    relatorio = await rodar(leitor, DOSSIE, regras=_regras(_achado()), resolver=APROVADOS)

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

    relatorio = await rodar(
        leitor, DOSSIE, regras=_regras(_achado(status_grafo1=status_grafo1)), resolver=APROVADOS
    )

    assert relatorio.apontamentos == ()
    assert [r.sinalizacoes for r in relatorio.sinalizados] == [(PROPOSTO,)]


async def test_inconclusivo_aparece_com_motivo_e_nunca_vira_pendencia() -> None:
    achado = _achado(situacao="inconclusivo", motivo="extração do documento em revisão")

    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=APROVADOS
    )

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
        await rodar(
            Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(*achados), resolver=APROVADOS
        )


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


# --------------------------------------------------------------------------- rodada 1 do Lince


@pytest.mark.parametrize(
    ("status", "destino"),
    [
        ({"TipoDocumento:TD-PROP": "proposto"}, "sinalizados"),
        ({}, "sinalizados"),  # ref que não existe no Grafo 1: sem comprovação, não vira pendência
        ({"TipoDocumento:TD-PROP": "rejeitado"}, "rejeitados"),
        ({"TipoDocumento:TD-PROP": "aprovado"}, "apontamentos"),
    ],
    ids=["proposto", "ausente", "rejeitado", "aprovado"],
)
async def test_status_das_refs_normativas_e_resolvido_pelo_motor(
    status: dict[str, str], destino: str
) -> None:
    """A regra omitiu `status_grafo1`: o motor resolve o status da ref do Grafo 1 citada."""
    achado = _achado(refs=("TipoDocumento:TD-PROP",), status_grafo1=())

    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=_resolver(status)
    )

    resultados = {
        "apontamentos": relatorio.apontamentos,
        "sinalizados": relatorio.sinalizados,
        "rejeitados": relatorio.rejeitados,
    }
    assert {k: len(v) for k, v in resultados.items()} == {k: int(k == destino) for k in resultados}
    if destino == "rejeitados":
        assert relatorio.rejeitados[0].sinalizacoes == ("rejeitado",)


async def test_rejeitado_informado_pela_regra_nao_vira_proposto() -> None:
    achado = _achado(status_grafo1=("aprovado", "rejeitado"))

    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=APROVADOS
    )

    assert relatorio.sinalizados == relatorio.apontamentos == ()
    assert [r.sinalizacoes for r in relatorio.rejeitados] == [("rejeitado",)]


async def test_achado_sem_ref_normativa_depende_so_da_verificacao() -> None:
    achado = _achado(refs=("Saldo:SINT-CT-001/conta/2026",), status_grafo1=())
    chamadas: list[list[str]] = []

    async def resolver(leitor: LeitorGrafo, refs: list[str], timeout_s: float) -> Mapping[str, str]:
        chamadas.append(refs)
        return {}

    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=resolver
    )

    assert len(relatorio.apontamentos) == 1
    assert chamadas == []  # nada do Grafo 1 citado: o banco nem é consultado


@pytest.mark.parametrize(
    ("ano", "esperado"), [(None, None), (0, None), ("2026", None), (2026, 2026)]
)
async def test_ano_desconhecido_vai_nulo_para_a_base_legal(
    ano: object, esperado: int | None
) -> None:
    leitor = Leitor([_verificacao("V02")], ano=ano)

    relatorio = await rodar(leitor, DOSSIE, regras=_regras(_achado()), resolver=APROVADOS)

    assert relatorio.ano_calendario == esperado
    assert leitor.chamadas[1][1] == {"ano": esperado}


@pytest.mark.parametrize(
    ("ano", "avalia"), [(2025, False), (None, False), (2026, True), (2027, True)]
)
async def test_verificacao_com_vigencia_propria_so_roda_no_periodo(
    ano: object, avalia: bool
) -> None:
    """V14/V15 começam em 2026: o motor aplica a vigência, num lugar só."""
    leitor = Leitor([_verificacao("V02", inicio=2026)], ano=ano)

    relatorio = await rodar(leitor, DOSSIE, regras=_regras(_achado()), resolver=APROVADOS)

    assert relatorio.avaliadas == (("V02",) if avalia else ())
    assert len(relatorio.apontamentos) == int(avalia)
    assert relatorio.verificacoes[0].vigente is avalia


async def test_verificacao_rejeitada_nao_roda_e_vai_para_o_encerramento() -> None:
    leitor = Leitor([_verificacao("V02", status="rejeitado")])

    relatorio = await rodar(leitor, DOSSIE, regras=_regras(_achado()), resolver=APROVADOS)

    assert relatorio.verificacoes_rejeitadas == ("V02",)
    assert relatorio.verificacoes == relatorio.apontamentos == ()


# --------------------------------------------------------------------------- rodada 2 do Lince


def _valor(ref_declarado: str, ref_documento: str) -> ValorComparado:
    return ValorComparado(
        campo="saldo",
        unidade="BRL",
        declarado=Decimal("10"),
        no_documento=Decimal("12"),
        ref_declarado=ref_declarado,
        ref_documento=ref_documento,
    )


def test_citacoes_juntam_alvo_refs_documentos_e_os_dois_lados_de_cada_valor() -> None:
    doc_a, doc_b = f"Documento:{'a' * 64}", f"Documento:{'b' * 64}"
    achado = _achado(
        situacao="divergente",
        documentos=(doc_a,),
        valores=(_valor("TipoDocumento:TD-ESCRITURA", doc_b), _valor("Saldo:x", doc_a)),
    )

    assert achado.citacoes == (ITEM, "TipoDocumento:TD-ESCRITURA", doc_a, doc_b, "Saldo:x")
    assert achado.documentos_confrontados == (doc_a, doc_b)


@pytest.mark.parametrize(
    ("status", "destino"),
    [("proposto", "sinalizados"), ("rejeitado", "rejeitados"), ("aprovado", "apontamentos")],
)
@pytest.mark.parametrize("lado", ["ref_declarado", "ref_documento"])
async def test_ref_normativa_so_na_comparacao_tem_o_status_resolvido(
    status: str, destino: str, lado: str
) -> None:
    """A ref do Grafo 1 citada só num lado do valor comparado passa pela mesma resolução."""
    refs = {"ref_declarado": "Saldo:x", "ref_documento": "Saldo:y"} | {lado: "TipoDocumento:TD-V"}
    achado = _achado(situacao="divergente", refs=(), status_grafo1=(), valores=(_valor(**refs),))

    relatorio = await rodar(
        Leitor([_verificacao("V02")]),
        DOSSIE,
        regras=_regras(achado),
        resolver=_resolver({"TipoDocumento:TD-V": status}),
    )

    resultados = {
        "apontamentos": relatorio.apontamentos,
        "sinalizados": relatorio.sinalizados,
        "rejeitados": relatorio.rejeitados,
    }
    assert {k: len(v) for k, v in resultados.items()} == {k: int(k == destino) for k in resultados}


# ------------------------------- aprovação no motor (decisão do Maestro, base legal pendente)


async def test_sem_base_legal_aprovada_o_apontamento_sai_com_a_base_pendente() -> None:
    verificacao = _verificacao("V02") | {"base_legal_proposta": ["Dispositivo:lei-x-art-1"]}
    relatorio = await rodar(
        Leitor([verificacao]), DOSSIE, regras=_regras(_achado()), resolver=APROVADOS
    )
    (r,) = relatorio.apontamentos  # a base legal não é pré-condição
    assert r.base_legal == ()
    assert r.base_legal_pendente is True
    assert r.base_legal_proposta == ("Dispositivo:lei-x-art-1",)  # listada, nunca como base
    assert r.sinalizacoes == ()
    assert r.motivos == ()


async def test_com_base_legal_aprovada_nao_ha_pendencia_de_base() -> None:
    relatorio = await rodar(
        Leitor([_verificacao("V02", base=("Dispositivo:lei-y-art-2",))]),
        DOSSIE,
        regras=_regras(_achado()),
        resolver=APROVADOS,
    )
    (r,) = relatorio.apontamentos
    assert (r.base_legal, r.base_legal_pendente) == (("Dispositivo:lei-y-art-2",), False)


@pytest.mark.parametrize(
    ("verificacao", "achado", "resolver", "destino", "motivo"),
    [
        ("proposto", {}, APROVADOS, "sinalizados", "Verificacao:V02 proposto"),
        ("aprovado", {"status_grafo1": ("aprovado", "proposto")}, APROVADOS, "sinalizados",
         "vínculo do Grafo 1 usado pela regra proposto"),
        ("aprovado", {}, _resolver({"TipoDocumento:TD-ESCRITURA": "proposto"}), "sinalizados",
         "TipoDocumento:TD-ESCRITURA proposto"),
        ("aprovado", {}, _resolver({}), "sinalizados", "TipoDocumento:TD-ESCRITURA ausente"),
        ("aprovado", {}, _resolver({"TipoDocumento:TD-ESCRITURA": "rejeitado"}), "rejeitados",
         "TipoDocumento:TD-ESCRITURA rejeitado"),
    ],
)  # fmt: skip
async def test_elemento_estrutural_nao_aprovado_nao_aponta_e_diz_o_motivo(
    verificacao: str, achado: dict[str, Any], resolver: Any, destino: str, motivo: str
) -> None:
    relatorio = await rodar(
        Leitor([_verificacao("V02", status=verificacao)]),
        DOSSIE,
        regras=_regras(_achado(**achado)),
        resolver=resolver,
    )
    assert relatorio.apontamentos == ()
    (r,) = getattr(relatorio, destino)
    assert any(m.startswith(motivo) for m in r.motivos), r.motivos


# ------------------------------------------------ CONFRONTA no motor, num lugar só (Maestro)


class _RegraQueConfronta(_Regra):
    confronta: ClassVar[tuple[str, ...]] = ("TD-ESCRITURA", "TD-RELATORIO")


def _com_confronta(*vinculos: tuple[str, str]) -> dict[str, Any]:
    return _verificacao("V02") | {"confronta": [{"tipo": t, "status": s} for t, s in vinculos]}


DOIS_TIPOS = _resolver(
    {"TipoDocumento:TD-ESCRITURA": "aprovado", "TipoDocumento:TD-RELATORIO": "aprovado"}
)


@pytest.mark.parametrize(
    ("regra", "vinculos", "destino", "motivo"),
    [
        # a regra declara o que confronta: o vínculo ausente conta como proposto
        (_RegraQueConfronta, [("TD-ESCRITURA", "aprovado")], "sinalizados",
         "CONFRONTA V02 -> TipoDocumento:TD-RELATORIO ausente (conta como proposto)"),
        (_RegraQueConfronta, [("TD-ESCRITURA", "aprovado"), ("TD-RELATORIO", "proposto")],
         "sinalizados", "CONFRONTA V02 -> TipoDocumento:TD-RELATORIO proposto"),
        # o tipo citado pelo achado, quando a verificação o confronta, também conta
        (_Regra, [("TD-ESCRITURA", "rejeitado")], "rejeitados",
         "CONFRONTA V02 -> TipoDocumento:TD-ESCRITURA rejeitado"),
        (_RegraQueConfronta, [("TD-ESCRITURA", "aprovado"), ("TD-RELATORIO", "aprovado")],
         "apontamentos", None),
        # tipo citado sem CONFRONTA (vem do EXIGE, por exemplo) e não declarado: não conta
        (_Regra, [], "apontamentos", None),
    ],
)  # fmt: skip
async def test_motor_confere_o_confronta_da_verificacao(
    regra: type[_Regra],
    vinculos: list[tuple[str, str]],
    destino: str,
    motivo: str | None,
) -> None:
    relatorio = await rodar(
        Leitor([_com_confronta(*vinculos)]),
        DOSSIE,
        regras={"V02": regra([_achado()])},
        resolver=DOIS_TIPOS,  # os dois nós aprovados: só o vínculo decide
    )
    (r,) = getattr(relatorio, destino)
    if motivo is None:
        assert r.motivos == ()
    else:
        assert motivo in r.motivos


async def test_base_legal_citada_nao_aprovada_nao_bloqueia_e_vai_para_a_proposta() -> None:
    achado = _achado(refs=("TipoDocumento:TD-ESCRITURA", "Dispositivo:lei-z-art-3"))
    resolver = _resolver(
        {"TipoDocumento:TD-ESCRITURA": "aprovado", "Dispositivo:lei-z-art-3": "proposto"}
    )
    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=resolver
    )
    (r,) = relatorio.apontamentos
    assert r.base_legal_proposta == ("Dispositivo:lei-z-art-3",)
    assert r.base_legal_pendente is True


async def test_base_legal_rejeitada_citada_some_da_base_e_fica_so_no_rastro(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Decisão do Maestro (#185): o Dispositivo rejeitado pelo consultor não aparece como base
    de forma alguma, nem como proposto. O apontamento não é bloqueado, mantém os documentos e
    a referência rejeitada fica só em base_legal_ignorada (e no log, sem PII)."""
    achado = _achado(
        refs=("TipoDocumento:TD-ESCRITURA", "Dispositivo:lei-z-art-3"),
        documentos=(f"Documento:{'d' * 64}",),
    )
    resolver = _resolver(
        {"TipoDocumento:TD-ESCRITURA": "aprovado", "Dispositivo:lei-z-art-3": "rejeitado"}
    )
    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=resolver
    )
    (r,) = relatorio.apontamentos
    assert "Dispositivo:lei-z-art-3" not in r.achado.citacoes
    assert r.achado.documentos == (f"Documento:{'d' * 64}",)
    assert (r.base_legal, r.base_legal_proposta, r.base_legal_pendente) == ((), (), True)
    assert r.base_legal_ignorada == ("Dispositivo:lei-z-art-3 rejeitado",)


@pytest.mark.parametrize(
    ("no", "destino"), [("proposto", "sinalizados"), ("rejeitado", "rejeitados")]
)
async def test_tipo_declarado_e_nao_citado_tambem_tem_o_no_conferido(no: str, destino: str) -> None:
    """Lince (#185, 1): a regra declara TD-ESCRITURA e TD-RELATORIO, os dois CONFRONTA estão
    aprovados e o achado só cita TD-ESCRITURA. O nó TD-RELATORIO conta no destino."""
    resolver = _resolver(
        {"TipoDocumento:TD-ESCRITURA": "aprovado", "TipoDocumento:TD-RELATORIO": no}
    )
    relatorio = await rodar(
        Leitor([_com_confronta(("TD-ESCRITURA", "aprovado"), ("TD-RELATORIO", "aprovado"))]),
        DOSSIE,
        regras={"V02": _RegraQueConfronta([_achado()])},
        resolver=resolver,
    )
    assert relatorio.apontamentos == ()
    (r,) = getattr(relatorio, destino)
    assert f"TipoDocumento:TD-RELATORIO {no}" in r.motivos
    assert "TipoDocumento:TD-RELATORIO" not in r.achado.refs  # não entra nas refs


def _linha_exige(tipo: str, status_e: str) -> dict[str, Any]:
    return {"item": ITEM, "ano": 2026, "tipo_item": "TI-IMOVEL", "status_ti": "aprovado",
            "grupo": "G1", "condicao": None, "status_e": status_e, "tipo_documento": tipo,
            "status_td": "aprovado", "documentos": []}  # fmt: skip


@pytest.mark.parametrize(
    ("escritura", "matricula", "proposto"),
    [("proposto", "aprovado", "TD-ESCRITURA"), ("aprovado", "proposto", "TD-MATRICULA")],
)
async def test_motivo_nomeia_o_exige_que_nao_esta_aprovado(
    escritura: str, matricula: str, proposto: str
) -> None:
    """Lince (#185, 4): alternar qual de dois EXIGE do mesmo grupo está proposto muda o
    motivo, que diz a relação, as pontas e o status."""
    from irpf_ai.checks.verificador.regras import exigencias

    (achado,) = exigencias.achados(
        "V02", [_linha_exige("TD-ESCRITURA", escritura), _linha_exige("TD-MATRICULA", matricula)]
    )
    resolver = _resolver({"TipoItem:TI-IMOVEL": "aprovado", "TipoDocumento:TD-ESCRITURA":
                          "aprovado", "TipoDocumento:TD-MATRICULA": "aprovado"})  # fmt: skip
    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=resolver
    )
    (r,) = relatorio.sinalizados
    assert r.motivos == (f"EXIGE TipoItem:TI-IMOVEL -> TipoDocumento:{proposto} proposto",)


# --------------------------------------------------------- rodada 3 do Lince no #185 (Maestro)


async def test_base_rejeitada_sai_tambem_dos_valores_comparados() -> None:
    """O Dispositivo rejeitado não aparece em lugar nenhum: nem nas refs nem num lado dos
    valores comparados (que viram valores_json). Só em base_legal_ignorada. O valor comparado
    fica, com aquele lado sem ref."""
    rejeitado = "Dispositivo:lei-z-art-3"
    achado = _achado(
        refs=("TipoDocumento:TD-ESCRITURA", rejeitado),
        documentos=(f"Documento:{'d' * 64}",),
        valores=(
            ValorComparado(campo="limite", unidade="BRL", declarado=Decimal("10"),
                           no_documento=Decimal("12"), ref_declarado=rejeitado,
                           ref_documento=f"Documento:{'d' * 64}"),
            ValorComparado(campo="saldo", unidade="BRL", declarado=Decimal("1"),
                           no_documento=Decimal("1"), ref_declarado="Saldo:declarado",
                           ref_documento=f"Documento:{'d' * 64}"),
        ),
    )  # fmt: skip
    resolver = _resolver({"TipoDocumento:TD-ESCRITURA": "aprovado", rejeitado: "rejeitado"})
    relatorio = await rodar(
        Leitor([_verificacao("V02")]), DOSSIE, regras=_regras(achado), resolver=resolver
    )
    (r,) = relatorio.apontamentos
    assert rejeitado not in r.achado.citacoes
    # Decisão do Maestro (rodada dirigida): a norma some, os VALORES e os DOCUMENTOS ficam.
    assert [v.campo for v in r.achado.valores] == ["limite", "saldo"]
    limite = r.achado.valores[0]
    assert (limite.ref_declarado, limite.ref_documento) == (None, f"Documento:{'d' * 64}")
    assert (limite.declarado, limite.no_documento, limite.confere) == (10, 12, False)
    assert r.base_legal_ignorada == (f"{rejeitado} rejeitado",)
    assert r.achado.documentos == (f"Documento:{'d' * 64}",)


def _linha_v04(exige_ancora: str = "aprovado") -> dict[str, Any]:
    return {"item": ITEM, "ano": 2026, "tipo_item": "TI-PARTICIPACAO-SOCIETARIA",
            "status_ti": "aprovado", "status_ancora": ["aprovado", exige_ancora],
            "ancora": [{"tipo_documento": "TD-BALANCO-PARTICIPACAO", "exige": exige_ancora}],
            "grupo": "G2", "condicao": None, "status_e": "aprovado",
            "tipo_documento": "TD-ATO-SOCIETARIO", "status_td": "aprovado", "documentos": []}  # fmt: skip


@pytest.mark.parametrize(
    ("exige", "confronta", "no", "motivo"),
    [
        ("proposto", "aprovado", "aprovado",
         "EXIGE TipoItem:TI-PARTICIPACAO-SOCIETARIA -> TipoDocumento:TD-BALANCO-PARTICIPACAO proposto"),
        ("aprovado", "proposto", "aprovado",
         "CONFRONTA V04 -> TipoDocumento:TD-BALANCO-PARTICIPACAO proposto"),
        ("aprovado", "aprovado", "proposto", "TipoDocumento:TD-BALANCO-PARTICIPACAO proposto"),
    ],
)  # fmt: skip
async def test_ancora_da_v04_nomeia_o_elemento_nao_aprovado(
    exige: str, confronta: str, no: str, motivo: str
) -> None:
    """Lince (#185, item 4): EXIGE, CONFRONTA e nó da âncora (o balanço), cada um pelo nome."""
    from irpf_ai.checks.verificador.regras import exigencias

    (achado,) = exigencias.achados("V04", [_linha_v04(exige)])
    achado = achado.model_copy(update={"verificacao": "V04"})
    resolver = _resolver({"TipoItem:TI-PARTICIPACAO-SOCIETARIA": "aprovado",
                          "TipoDocumento:TD-ATO-SOCIETARIO": "aprovado",
                          "TipoDocumento:TD-BALANCO-PARTICIPACAO": no})  # fmt: skip
    verificacao = _verificacao("V04") | {
        "confronta": [{"tipo": "TD-BALANCO-PARTICIPACAO", "status": confronta}]
    }

    class _V04(_Regra):
        codigo: ClassVar[str] = "V04"

    relatorio = await rodar(
        Leitor([verificacao]), DOSSIE, regras={"V04": _V04([achado])}, resolver=resolver
    )
    (r,) = relatorio.sinalizados
    assert r.motivos == (motivo,)


# ---------------------------------------- situação `sinalizado` (ADR 0014, primeiro uso: V15)


def test_sinalizado_e_situacao_do_contrato_sem_motivo() -> None:
    from irpf_ai.checks.verificador.contrato import ATENCAO, PENDENCIAS

    a = _achado(situacao="sinalizado", explicacao="Rendimentos acima do limite: atenção.")
    assert a.situacao == ATENCAO
    assert ATENCAO not in PENDENCIAS
    with pytest.raises(ValidationError):
        _achado(situacao="sinalizado", motivo="não cabe aqui")  # motivo só no inconclusivo


@pytest.mark.parametrize(
    ("resolver", "destino"), [(APROVADOS, "apontamentos"), (_resolver({}), "sinalizados")]
)
async def test_achado_sinalizado_segue_o_destino_dos_outros(resolver: Any, destino: str) -> None:
    """Com tudo aprovado, vira apontamento (gravado, para o consultor marcar ciente); com
    elemento só proposto, vai para o DESTINO sinalizados como qualquer achado."""
    relatorio = await rodar(
        Leitor([_verificacao("V02")]),
        DOSSIE,
        regras=_regras(_achado(situacao="sinalizado")),
        resolver=resolver,
    )
    (r,) = getattr(relatorio, destino)
    assert r.achado.situacao == "sinalizado"


# ------------------------------------------- dossiê sem documentos carregados (#347, ADR 0017)


class _RegraDe:
    def __init__(self, codigo: str, achados: list[Achado]) -> None:
        self.codigo, self.versao, self.achados = codigo, f"{codigo.lower()}-teste.1", achados

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        return self.achados


def _sem_documentos(**regras: list[Achado]) -> tuple[Any, dict[str, Regra]]:
    tipos = {"V02": "completude", "V04": "completude", "V09": "consistencia",
             "V15": "completude"}  # fmt: skip
    verificacoes = [_verificacao(c, tipo=tipos[c]) for c in sorted(regras)]
    leitor = Leitor(verificacoes, documentos_carregados=False)
    return leitor, {c: _RegraDe(c, a) for c, a in regras.items()}  # type: ignore[misc]


async def test_sem_documentos_nao_ha_apontamento_de_completude_e_sai_um_resultado_do_dossie() -> (
    None
):
    leitor, regras = _sem_documentos(V02=[_achado(), _achado(alvo=f"{ITEM}-2")])
    relatorio = await rodar(leitor, DOSSIE, regras=regras, resolver=APROVADOS)
    assert relatorio.apontamentos == relatorio.sinalizados == relatorio.inconclusivos == ()
    aviso = relatorio.documentos_nao_carregados
    assert aviso is not None
    assert aviso.ref == f"Dossie:{DOSSIE}"
    assert aviso.mensagem == f"os documentos do dossiê {DOSSIE} ainda não foram carregados"
    assert aviso.suprimidos == (("V02", 2),)
    (v02,) = relatorio.verificacoes
    assert v02.suspensa
    assert relatorio.avaliadas == ()  # a gravação não encerra o que a V02 apontou antes


async def test_sem_documentos_o_que_compara_a_propria_declaracao_segue() -> None:
    divergente = _achado("V09", situacao="divergente", explicacao="Saldo de abertura difere.")
    sinalizado = _achado("V15", situacao="sinalizado", explicacao="Acima de R$ 600 mil.")
    consistencia = _achado("V09", alvo=f"{ITEM}-2", situacao="inconclusivo",
                           motivo="sem saldo do ano anterior", explicacao="Sem saldo.")  # fmt: skip
    completude = _achado("V04", situacao="inconclusivo", motivo="documento de outro ano",
                         explicacao="Só documento de outro ano.")  # fmt: skip
    leitor, regras = _sem_documentos(
        V04=[completude, _achado("V04", alvo=f"{ITEM}-3")],
        V09=[divergente, consistencia],
        V15=[sinalizado],
    )
    relatorio = await rodar(leitor, DOSSIE, regras=regras, resolver=APROVADOS)
    assert {r.achado.verificacao for r in relatorio.apontamentos} == {"V09", "V15"}
    assert [r.achado.verificacao for r in relatorio.inconclusivos] == ["V09"]
    assert relatorio.documentos_nao_carregados is not None
    assert relatorio.documentos_nao_carregados.suprimidos == (("V04", 2),)
    assert {v.codigo for v in relatorio.verificacoes if v.suspensa} == {"V04"}
    assert set(relatorio.avaliadas) == {"V09", "V15"}


async def test_sem_documentos_e_nada_suprimido_ainda_sai_o_resultado_do_dossie() -> None:
    leitor, regras = _sem_documentos(V02=[])
    relatorio = await rodar(leitor, DOSSIE, regras=regras, resolver=APROVADOS)
    assert relatorio.documentos_nao_carregados is not None
    assert relatorio.documentos_nao_carregados.suprimidos == ()
    assert relatorio.avaliadas == ("V02",)


async def test_com_documentos_ou_sem_a_marca_nada_muda() -> None:
    leitor = Leitor([_verificacao("V02")])
    relatorio = await rodar(leitor, DOSSIE, regras=_regras(_achado()), resolver=APROVADOS)
    assert len(relatorio.apontamentos) == 1
    assert relatorio.documentos_nao_carregados is None
    assert not relatorio.verificacoes[0].suspensa


def test_a_consulta_do_dossie_le_a_marca_com_ausente_valendo_true() -> None:
    assert "coalesce(d.documentos_carregados, true) AS documentos_carregados" in consultas.DOSSIE
