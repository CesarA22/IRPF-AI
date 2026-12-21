from collections.abc import Mapping
from typing import Any, LiteralString

import pytest
from neo4j import Record
from neo4j.time import Date

from irpf_ai.agents.answer.context import Consultas, para_json, resolver_refs
from irpf_ai.agents.answer.schema import RefInvalidaError, make_ref, parse_ref


class LeitorFalso:
    def __init__(self, registros: list[dict[str, Any]] | None = None) -> None:
        self.registros = registros or []
        self.chamadas: list[tuple[str, dict[str, Any], float | None]] = []

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        self.chamadas.append((cypher, dict(params or {}), timeout_s))
        return [Record(r.items()) for r in self.registros]


@pytest.mark.parametrize(
    ("ref", "esperado"),
    [
        ("TipoItem:TI-IMOVEL", ("TipoItem", "TI-IMOVEL")),
        ("SecaoDeclaracao:11", ("SecaoDeclaracao", 11)),
        ("Consulta:3", ("Consulta", 3)),
        # URN com `:` na chave: só o primeiro `:` separa o label.
        ("Dispositivo:urn:lex:br:federal:lei:1995;9250!art25",
         ("Dispositivo", "urn:lex:br:federal:lei:1995;9250!art25")),
    ],
)  # fmt: skip
def test_parse_ref(ref: str, esperado: tuple[str, str | int]) -> None:
    assert parse_ref(ref) == esperado


@pytest.mark.parametrize(
    "ref", ["TipoItem", "TipoItem:", "SchemaMigration:1", "CargaControle:normativo",
            "SecaoDeclaracao:onze", "Consulta:x"]
)  # fmt: skip
def test_parse_ref_rejeita_formato_e_labels_internos(ref: str) -> None:
    with pytest.raises(RefInvalidaError):
        parse_ref(ref)


def test_make_ref_rejeita_label_fora_do_esquema() -> None:
    assert make_ref("Dossie", "CT-001") == "Dossie:CT-001"
    with pytest.raises(RefInvalidaError):
        make_ref("SchemaMigration", 1)


def test_para_json_converte_tipos_do_driver() -> None:
    assert para_json({"d": Date(2026, 12, 31), "l": [1, 2.5, None], "m": {"x": True}}) == {
        "d": "2026-12-31", "l": [1, 2.5, None], "m": {"x": True}
    }  # fmt: skip
    with pytest.raises(TypeError):
        para_json(object())


async def test_consultas_numera_por_requisicao_e_guarda_tudo() -> None:
    leitor = LeitorFalso([{"a": 1, "d": Date(2026, 1, 2)}])
    consultas = Consultas(leitor, timeout_s=2.5)

    linhas, ms = await consultas.ler("RETURN 1", {"p": 1})
    primeira = consultas.registrar(
        rota="ferramenta", ferramenta="x", cypher="RETURN 1", params={"p": 1},
        linhas=linhas, refs_por_linha=[["Dossie:CT-001"]], latency_ms=ms,
    )  # fmt: skip
    segunda = consultas.registrar(
        rota="ferramenta", ferramenta="y", cypher="RETURN 2", params={}, linhas=[],
        refs_por_linha=[], latency_ms=0.0, filtros={"termo": "imóvel"}, derivacao="em código",
    )  # fmt: skip

    assert linhas == [{"a": 1, "d": "2026-01-02"}]
    assert leitor.chamadas == [("RETURN 1", {"p": 1}, 2.5)]
    assert (primeira.ref, segunda.ref) == ("Consulta:1", "Consulta:2")
    assert segunda.filtros == {"termo": "imóvel"}
    assert consultas.itens == [primeira, segunda]


async def test_resolvedor_monta_um_ramo_por_label_e_chaves_por_parametro() -> None:
    leitor = LeitorFalso(
        [
            {"label": "TipoItem", "chave": "TI-X", "status": "proposto", "origem": "llm",
             "props": [["codigo", "TI-X"], ["nome", "X"], ["descricao", None]]},
            {"label": "Trecho", "chave": "t1", "status": "aprovado", "origem": "manual",
             "props": [["id", "t1"], ["texto", "texto do trecho"]]},
        ]
    )  # fmt: skip

    itens = await resolver_refs(
        leitor, ["TipoItem:TI-X", "Trecho:t1", "TipoItem:TI-X", "Consulta:1"], timeout_s=1.0
    )

    [(cypher, params, _)] = leitor.chamadas
    assert cypher.count("UNION ALL") == 1
    assert params == {
        "k0": ["TI-X"], "p0": ["codigo", "nome", "natureza", "descricao"],
        "k1": ["t1"], "p1": ["id", "texto"],
    }  # fmt: skip
    assert "embedding" not in params["p1"]
    assert "TI-X" not in cypher  # chave só por parâmetro
    assert itens["TipoItem:TI-X"].status == "proposto"
    assert itens["TipoItem:TI-X"].props == {"codigo": "TI-X", "nome": "X"}  # None some
    assert itens["Trecho:t1"].texto == "texto do trecho"


async def test_resolvedor_sem_nos_nao_consulta() -> None:
    leitor = LeitorFalso()
    assert await resolver_refs(leitor, ["Consulta:1"], timeout_s=1.0) == {}
    assert leitor.chamadas == []


def test_grafo_2_nao_le_status_de_aprovacao() -> None:
    from irpf_ai.agents.answer.context import _ramo

    assert "null AS status" in _ramo("Dossie", 0)
    assert "coalesce(n.status, 'proposto') AS status" in _ramo("TipoItem", 0)
