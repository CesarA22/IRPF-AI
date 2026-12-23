"""Checklist esperado x recebido do Orquestrador (#169), com o leitor falso."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar, LiteralString

import pytest

from irpf_ai.agents.orquestrador import checklist
from irpf_ai.checks.verificador.contrato import Achado
from irpf_ai.checks.verificador.motor import DossieInexistenteError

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
    ) -> None:
        self.itens, self.ecac, self.existe, self.ano = itens, ecac or [], existe, ano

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
        return []


@pytest.fixture(autouse=True)
def _sem_regras(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checklist, "REGRAS", {})


async def _montar(*itens: dict[str, Any], **kw: Any) -> checklist.Checklist:
    return await checklist.montar(_Leitor(list(itens), **kw), "D")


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
    assert c.ano_calendario is None


async def test_proposto_vai_no_status() -> None:
    c = await _montar(_linha(status_e="proposto"))
    assert c.itens[0].status_grafo1 == ("aprovado", "proposto")


# ---------------------------------------------------------------------- e-CAC


def _ecac(n: int, natureza: str = "imposto_pago_darf") -> dict[str, Any]:
    return {"id": f"D/documento/rel/linha-{n:02d}", "natureza": natureza, "documento": "r" * 64}


class _Regra:
    codigo: ClassVar[str] = "V03"
    versao: ClassVar[str] = "teste"

    def __init__(self, achados: list[Achado]) -> None:
        self.achados = achados

    async def avaliar(self, leitor: Any, dossie: str) -> list[Achado]:
        return self.achados


def _achado(n: int, situacao: str) -> Achado:
    return Achado(
        verificacao="V03",
        alvo=f"FatoFiscal:D/documento/rel/linha-{n:02d}",
        situacao=situacao,  # type: ignore[arg-type]
        explicacao="x",
        motivo="m" if situacao == "inconclusivo" else None,
        documentos=(f"Documento:{'r' * 64}",),
    )


async def test_ecac_sem_regra_registrada_fica_a_conferir() -> None:
    c = await _montar(ecac=[_ecac(1), _ecac(2, "rendimento_tributavel_pj")])
    assert {(i.tipo, i.situacao) for i in c.itens} == {
        ("imposto_pago_darf", "a_conferir"),
        ("rendimento_tributavel_pj", "a_conferir"),
    }
    assert {i.tipos_aceitos for i in c.itens} == {("TD-DARF",), ("TD-INFORME-RENDIMENTOS-PJ",)}


async def test_ecac_situacao_pelas_regras(monkeypatch: pytest.MonkeyPatch) -> None:
    regra = _Regra([_achado(1, "pendente"), _achado(2, "inconclusivo")])
    monkeypatch.setattr(checklist, "REGRAS", {"V03": regra})
    c = await _montar(ecac=[_ecac(1), _ecac(2), _ecac(3)])
    assert [i.situacao for i in c.itens] == ["faltando", "a_conferir", "recebido"]
    assert c.itens[2].documentos == (f"Documento:{'r' * 64}",)


async def test_checklist_sem_cpf() -> None:
    c = await _montar(_linha(), ecac=[_ecac(1)])
    assert "cpf" not in c.model_dump_json().lower()
