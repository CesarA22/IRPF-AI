"""Checklist esperado x recebido do Orquestrador (#169), com o leitor falso."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

import pytest

from irpf_ai.agents.orquestrador import checklist
from irpf_ai.checks.verificador.motor import DossieInexistenteError
from irpf_ai.checks.verificador.regras import fontes, grafo1, v01
from tests.unit.checks.fontes_ecac import bruto, informe, linha

ITEM = "D/quotas"
SOCIETARIA = "houve alteração societária no ano"
LUCROS = "houve pagamento de lucros apurados até 2025"


def _linha(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "item": ITEM, "ano": 2026, "tipo_item": "TI-PARTICIPACAO-SOCIETARIA",
        "tipo_item_nome": "Participação", "status_ti": "aprovado", "grupo": "G1",
        "condicao": None, "status_e": "aprovado", "tipo_documento": "TD-BALANCO-PARTICIPACAO",
        "status_td": "aprovado", "documentos": [], "movimentos": [],
    }  # fmt: skip
    return {**base, **kw}


class _Leitor:
    def __init__(
        self,
        itens: list[dict[str, Any]],
        ecac: list[dict[str, Any]] | None = None,
        *,
        existe: bool = True,
        ano: int | None = 2026,
        v03: dict[str, Any] | None = None,
        fontes: dict[str, Any] | None = None,
        confronta: str = "aprovado",
        confronta_v03: dict[str, str] | None = None,
    ) -> None:
        self.itens, self.ecac, self.existe, self.ano = itens, ecac or [], existe, ano
        self.v03, self.fontes, self.confronta = v03, fontes, confronta
        self.confronta_v03 = (
            {"TD-RELACAO-DARFS": "aprovado", "TD-DARF": "aprovado"}
            if confronta_v03 is None
            else confronta_v03
        )

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        if cypher == checklist.consultas.DOSSIE:
            return [{"id": "D", "ano_calendario": self.ano}] if self.existe else []
        if cypher == checklist.CONSULTA_ITENS:
            return self.itens
        if cypher == checklist.CONSULTA_ECAC:
            return self.ecac
        if cypher == checklist.v03.CONSULTA:
            return [self.v03] if self.v03 is not None else []  # V03 sem avaliação
        if cypher == fontes.CONSULTA:
            return [self.fontes] if self.fontes is not None else []
        if cypher == grafo1.STATUS:
            if (params or {}).get("codigo") == "V03":
                vinculos = [{"tipo": t, "status": s} for t, s in self.confronta_v03.items()]
                return [{"confronta": vinculos}]
            tipos = fontes.TIPOS
            return [{"confronta": [{"tipo": t, "status": self.confronta} for t in tipos]}]
        return []


def _resolver(status: Mapping[str, str] | None = None) -> Any:
    """Status das refs do Grafo 1: aprovado, salvo o que o mapa disser."""

    async def resolver(leitor: Any, refs: list[str], timeout_s: float) -> Mapping[str, str]:
        return {r: (status or {}).get(r, "aprovado") for r in refs}

    return resolver


async def _montar(
    *itens: dict[str, Any], status: Mapping[str, str] | None = None, **kw: Any
) -> checklist.Checklist:
    return await checklist.montar(_Leitor(list(itens), **kw), "D", resolver=_resolver(status))


async def test_dossie_inexistente() -> None:
    with pytest.raises(DossieInexistenteError):
        await _montar(existe=False)


async def test_grupo_recebido_faltando_outro_ano_e_sem_ano() -> None:
    c = await _montar(
        _linha(grupo="G1", documentos=[{"hash": "a" * 64, "ano": 2026}]),
        _linha(grupo="G2", tipo_documento="TD-X"),
        _linha(grupo="G3", tipo_documento="TD-Y", documentos=[{"hash": "b" * 64, "ano": 2025}]),
        _linha(grupo="G4", tipo_documento="TD-Z", documentos=[{"hash": "c" * 64, "ano": None}]),
    )
    assert [(i.grupo, i.situacao) for i in c.itens] == [
        ("G1", "recebido"),
        ("G2", "faltando"),
        ("G3", "outro_ano"),
        ("G4", "sem_ano"),
    ]
    assert c.itens[0].documentos == (f"Documento:{'a' * 64}",)
    assert c.ano_calendario == 2026
    assert [i.grupo for i in c.faltando] == ["G2"]


async def test_alternativos_no_mesmo_grupo_basta_um() -> None:
    c = await _montar(
        _linha(tipo_documento="TD-ESCRITURA"),
        _linha(tipo_documento="TD-MATRICULA", documentos=[{"hash": "a" * 64, "ano": 2026}]),
    )
    (g,) = c.itens
    assert g.tipos_aceitos == ("TD-ESCRITURA", "TD-MATRICULA")
    assert g.situacao == "recebido"


async def test_condicao_conhecida_pelos_movimentos_do_ano() -> None:
    mov = [{"id": "D/quotas/movimento/1", "tipo": "aumento_capital"}]
    sem = await _montar(_linha(grupo="G2", condicao=SOCIETARIA, tipo_documento="TD-ATO"))
    assert (sem.itens[0].exigido, sem.itens[0].situacao) == (False, "nao_exigido")
    com = await _montar(
        _linha(grupo="G2", condicao=SOCIETARIA, tipo_documento="TD-ATO", movimentos=mov)
    )
    (g,) = com.itens
    assert (g.exigido, g.situacao) == (True, "faltando")
    assert "Movimento:D/quotas/movimento/1" in g.refs


async def test_condicao_sem_regra_fica_a_conferir() -> None:
    c = await _montar(_linha(grupo="G3", condicao=LUCROS, tipo_documento="TD-ATA"))
    (g,) = c.itens
    assert (g.exigido, g.situacao) == (None, "a_conferir")
    r = await _montar(
        _linha(grupo="G3", condicao=LUCROS, tipo_documento="TD-ATA",
               documentos=[{"hash": "a" * 64, "ano": 2026}])
    )  # fmt: skip
    assert r.itens[0].situacao == "recebido"


async def test_dossie_sem_ano_nao_afirma_falta() -> None:
    c = await _montar(_linha(ano=None), ano=None)
    assert c.itens[0].situacao == "a_conferir"
    assert c.itens[0].motivo == checklist.SEM_ANO
    assert c.ano_calendario is None


async def test_sem_ano_a_condicao_anual_nao_dispensa_o_documento() -> None:
    """Coruja (#173, 3): sem ano, a consulta não traz movimento; não é "não ocorreu"."""
    c = await _montar(
        _linha(ano=None, grupo="G2", condicao=SOCIETARIA, tipo_documento="TD-ATO"), ano=None
    )
    (g,) = c.itens
    assert (g.exigido, g.situacao, g.motivo) == (None, "a_conferir", checklist.SEM_ANO)


async def test_proposto_vai_no_status() -> None:
    c = await _montar(_linha(status_e="proposto"))
    assert c.itens[0].status_grafo1 == ("aprovado", "proposto")


# ---------------------------------------------------------------------- e-CAC

RELACAO = "r" * 64


def _ecac(n: int, natureza: str = "imposto_pago_darf", sufixo: str = "") -> dict[str, Any]:
    return {"id": f"D/documento/rel/linha-{n:02d}{sufixo}", "natureza": natureza,
            "documento": RELACAO}  # fmt: skip


def _v03(
    esperados: list[dict[str, Any]],
    recebidos: list[dict[str, Any]],
    *,
    codigos: tuple[str, ...] = ("0190",),
    status_td: str = "aprovado",
    status_verificacao: str = "aprovado",
) -> dict[str, Any]:
    """A linha que a consulta da V03 devolve (o casamento é o da própria V03)."""
    return {"codigos": list(codigos), "ancora": [["aprovado", "aprovado"]],
            "status_verificacao": status_verificacao,
            "confrontados": [{"tipo": "TD-DARF", "status": ["aprovado", status_td]}],
            "esperados": esperados, "recebidos": recebidos}  # fmt: skip


def _esperado(n: int, **kw: Any) -> dict[str, Any]:
    base = {"id": f"D/documento/rel/linha-{n:02d}", "codigo": "0190", "periodo": "2026-05",
            "valor": "1830.0", "data": "2026-06-30", "relacao": RELACAO}  # fmt: skip
    return {**base, **kw}


def _comprovante(n: int, **kw: Any) -> dict[str, Any]:
    base = {"id": f"D/fato/darf-{n}", "codigo": "0190", "periodo": "2026-05", "valor": "1830.00",
            "data": "2026-06-30", "tipo": "TD-DARF", "hash": f"{n}" * 64}  # fmt: skip
    return {**base, **kw}


async def test_ecac_sem_avaliacao_fica_a_conferir_com_o_motivo() -> None:
    c = await _montar(ecac=[_ecac(1), _ecac(2, "rendimento_tributavel_pj")])
    assert {(i.tipo, i.situacao) for i in c.itens} == {
        ("imposto_pago_darf", "a_conferir"),
        ("rendimento_tributavel_pj", "a_conferir"),
    }
    assert {i.tipos_aceitos for i in c.itens} == {("TD-DARF",), ("TD-INFORME-RENDIMENTOS-PJ",)}
    darf = next(i for i in c.itens if i.tipo == "imposto_pago_darf")
    assert darf.motivo == checklist.V03_SEM_AVALIACAO  # V03 rejeitada ou sem âncora
    fonte = next(i for i in c.itens if i.tipo == "rendimento_tributavel_pj")
    assert fonte.motivo == checklist.FONTE_SEM_CHAVE  # fora do relatório de fontes da V01


async def test_darf_recebido_so_com_cobertura_e_cita_o_comprovante() -> None:
    """Coruja (#173, 1): ausência de achado não é cobertura."""
    v03 = _v03(
        [_esperado(1), _esperado(2, valor="99.00"), _esperado(3, codigo="0211")],
        [_comprovante(7)],
    )
    c = await _montar(ecac=[_ecac(1), _ecac(2), _ecac(3)], v03=v03)
    coberta, pendente, fora = c.itens
    assert (coberta.situacao, pendente.situacao, fora.situacao) == (
        "recebido",
        "faltando",
        "a_conferir",
    )
    assert coberta.documentos == (f"Documento:{'7' * 64}", f"Documento:{RELACAO}")
    assert "FatoFiscal:D/fato/darf-7" in coberta.refs
    assert pendente.documentos == (f"Documento:{RELACAO}",)
    assert fora.motivo == checklist.DESFECHO_V03["fora_da_v03"][1]


async def test_darf_ambiguo_fica_a_conferir_citando_os_candidatos() -> None:
    v03 = _v03([_esperado(1), _esperado(2)], [_comprovante(7)])
    c = await _montar(ecac=[_ecac(1), _ecac(2)], v03=v03)
    assert {i.situacao for i in c.itens} == {"a_conferir"}
    assert all(f"Documento:{'7' * 64}" in i.documentos for i in c.itens)


@pytest.mark.parametrize(
    ("v03", "status"),
    [
        ({"status_verificacao": "proposto"}, {"Verificacao:V03": "proposto"}),
        ({"status_td": "proposto"}, {"TipoDocumento:TD-DARF": "proposto"}),
    ],
)
async def test_darf_coberto_leva_o_status_da_verificacao_e_do_tipo(
    v03: dict[str, Any], status: dict[str, str]
) -> None:
    """Coruja (#173, 2): V03 ou TD-DARF proposto aparece também na linha sem achado."""
    c = await _montar(
        ecac=[_ecac(1)], v03=_v03([_esperado(1)], [_comprovante(7)], **v03), status=status
    )
    (i,) = c.itens
    assert i.situacao == "recebido"
    assert i.status_grafo1 == ("aprovado", "proposto")
    assert "Verificacao:V03" in i.refs


def _do_relatorio(*linhas: dict[str, Any]) -> list[dict[str, Any]]:
    """As linhas do relatório como a consulta do checklist as vê (o mesmo FatoFiscal)."""
    return [{"id": x["id"], "natureza": x["natureza"], "documento": x["documento"]} for x in linhas]


async def _fontes(*linhas: dict[str, Any], informes: Any = None, **kw: Any) -> Any:
    return await _montar(ecac=_do_relatorio(*linhas), fontes=bruto(list(linhas), informes), **kw)


async def test_fonte_recebida_so_com_informe_que_cobre_e_cita_o_informe() -> None:
    """Coruja (#173, 1): a cobertura da V01 (regras.fontes), não a ausência de achado."""
    (i,) = (await _fontes(linha(), informes=[informe()])).itens
    assert (i.situacao, i.motivo) == ("recebido", None)
    assert f"Documento:{'i' * 64}" in i.documentos
    (sem,) = (await _fontes(linha())).itens
    assert (sem.situacao, sem.documentos) == ("faltando", (f"Documento:{'r' * 64}",))


async def test_fonte_em_duvida_ou_de_outro_ano_fica_a_conferir() -> None:
    (duvida,) = (await _fontes(linha(), informes=[informe(ok=False, fatos=[])])).itens
    assert (duvida.situacao, duvida.motivo) == ("a_conferir", v01.EM_DUVIDA)
    (outro,) = (await _fontes(linha(ano=2025))).itens
    assert (outro.situacao, outro.motivo) == ("a_conferir", checklist.FONTE_FORA_DO_ANO)


async def test_fonte_so_com_13o_tambem_pede_o_informe() -> None:
    """Coruja (#173, 4): o 13º sozinho é uma fonte; com as duas parcelas, um pedido só."""
    so_13 = linha("01-13o", natureza=fontes.EXCLUSIVO, codigo="13o", cnpj="33333333000191")
    tributavel = linha("02")
    decimo = linha("02-13o", natureza=fontes.EXCLUSIVO, codigo="13o")
    c = await _fontes(so_13, tributavel, decimo)
    primeira, segunda = c.itens
    assert (primeira.alvo, primeira.situacao) == (f"FatoFiscal:{so_13['id']}", "faltando")
    assert primeira.tipos_aceitos == ("TD-INFORME-RENDIMENTOS-PJ",)
    assert (segunda.alvo, segunda.situacao) == (f"FatoFiscal:{tributavel['id']}", "faltando")
    assert f"FatoFiscal:{decimo['id']}" in segunda.refs


async def test_fonte_sem_cnpj_nao_some_do_checklist() -> None:
    sem_cnpj = linha(cnpj=None)
    (i,) = (await _fontes(sem_cnpj)).itens
    assert (i.alvo, i.situacao, i.motivo) == (
        f"FatoFiscal:{sem_cnpj['id']}",
        "a_conferir",
        checklist.FONTE_SEM_CHAVE,
    )


@pytest.mark.parametrize(
    ("kw", "situacao", "status"),
    [
        ({"confronta": "rejeitado"}, "a_conferir", ("aprovado", "rejeitado")),
        ({"status": {"Verificacao:V01": "rejeitado"}}, "a_conferir", ("aprovado", "rejeitado")),
        ({"confronta": "proposto"}, "faltando", ("aprovado", "proposto")),
    ],
)
async def test_fonte_leva_o_status_da_v01_e_rejeitada_nao_avalia(
    kw: dict[str, Any], situacao: str, status: tuple[str, ...]
) -> None:
    (i,) = (await _fontes(linha(), **kw)).itens
    assert (i.situacao, i.status_grafo1) == (situacao, status)
    if situacao == "a_conferir":
        assert i.motivo == checklist.V01_SEM_AVALIACAO


async def test_checklist_sem_cpf() -> None:
    c = await _montar(_linha(), ecac=[_ecac(1)])
    assert "cpf" not in c.model_dump_json().lower()


@pytest.mark.parametrize(
    ("kw", "esperado"),
    [
        ({"confronta_v03": {"TD-RELACAO-DARFS": "rejeitado", "TD-DARF": "aprovado"}}, "rejeitado"),
        ({"confronta_v03": {"TD-RELACAO-DARFS": "aprovado"}}, "proposto"),  # sem CONFRONTA
        ({"status": {"TipoDocumento:TD-RELACAO-DARFS": "rejeitado"}}, "rejeitado"),
    ],
)
async def test_v03_sem_avaliacao_preserva_o_status_dos_tipos_e_vinculos(
    kw: dict[str, Any], esperado: str
) -> None:
    """Coruja (#173, rodada 2): a V03 que não avalia (conferir devolve None) não pode deixar a
    linha só com aprovado."""
    (i,) = (await _montar(ecac=[_ecac(1)], **kw)).itens
    assert (i.situacao, i.motivo) == ("a_conferir", checklist.V03_SEM_AVALIACAO)
    assert esperado in i.status_grafo1
    assert "TipoDocumento:TD-RELACAO-DARFS" in i.refs
