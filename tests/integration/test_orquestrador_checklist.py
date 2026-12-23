"""Checklist do Orquestrador (#169) medido nos 8 SINT-CT com o e-CAC sintético (#142).

O gabarito é derivado no teste, como combinado com o Garimpo: do ``dossies.yaml`` (os
documentos de cada item, suprimidos ou não), do ``gabarito.yaml`` (as supressões de ITEM) e do
``gabarito_ecac.yaml`` (os DARFs da relação). As supressões de fato (V05, V06...) não são do
checklist, que vem do EXIGE e do e-CAC. Banco exclusivo do módulo.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.agents.orquestrador import checklist
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines import ecac_sinteticos as ecac
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from irpf_ai.pipelines.sinteticos import (
    PREFIXO,
    SPEC_PADRAO,
    carregar_spec,
    gerar,
    plano_sintetico,
)
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-do-checklist-" + "c" * 32)
SPEC = carregar_spec(SPEC_PADRAO)
GABARITO = yaml.safe_load(Path("data/seed/sinteticos/gabarito.yaml").read_text(encoding="utf-8"))
GABARITO_ECAC = yaml.safe_load(ecac.GABARITO_ECAC.read_text(encoding="utf-8"))
DOSSIES = sorted(f"{PREFIXO}{d.id}" for d in SPEC.dossies)


def _executar(conn: Neo4jConn, plano: dict[str, Any]) -> None:
    executar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username,
             senha=conn.password, banco="neo4j")  # fmt: skip


@pytest.fixture(scope="module")
def grafo(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        _executar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "test"))
        _executar(
            neo4j_exclusivo,
            plano_sintetico(gerar(SPEC, lambda c: pseudonimizar_cpf(c, CHAVE)), "test"),
        )
        planos, _ = ecac.planos_ecac(
            SPEC, ecac.carregar_ecac(), "test",
            pseudonimizar_texto=lambda t: pseudonimizar_texto(t, CHAVE),
            pseudonimizar_cpf=lambda c: pseudonimizar_cpf(c, CHAVE),
        )  # fmt: skip
        for p in planos:
            _executar(neo4j_exclusivo, p)
        yield d
        d.execute_query("MATCH (n) DETACH DELETE n")


@pytest.fixture(scope="module")
def todos(neo4j_exclusivo: Neo4jConn, grafo: Driver) -> dict[str, Any]:
    async def montar() -> dict[str, Any]:
        auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
        g = GraphClient(
            AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth),
            database="neo4j",
            query_timeout_s=10,
        )
        try:
            return {d: await checklist.montar(g, d) for d in DOSSIES}
        finally:
            await g.close()

    return asyncio.run(montar())


def _supressoes_de_item() -> set[tuple[str, str, str]]:
    return {
        (s["dossie"], s["alvo"], s["documento_tipo"])
        for s in GABARITO["supressoes"]
        if s["alvo"].startswith("ItemPatrimonial:")
    }


def _documentos_criados() -> set[tuple[str, str, str]]:
    """(dossiê, alvo, tipo) de cada documento de item que o gerador cria."""
    criados = set()
    for d in SPEC.dossies:
        for it in d.itens:
            for doc in it.documentos:
                if not doc.suprimido:
                    alvo = f"ItemPatrimonial:{PREFIXO}{d.id}/{it.chave}"
                    criados.add((f"{PREFIXO}{d.id}", alvo, doc.tipo))
    return criados


def _periodo_divergente() -> set[tuple[str, str]]:
    return {
        (v["dossie"], v["alvo"])
        for v in GABARITO["divergencias"]
        if v["verificacao"] == "V11" and v["tipo"] == "periodo"
    }


def test_faltando_no_patrimonio_sao_exatamente_as_supressoes_de_item(
    todos: dict[str, Any],
) -> None:
    faltando = {
        (dossie, i.alvo, t)
        for dossie, c in todos.items()
        for i in c.itens
        if i.origem == "patrimonio" and i.situacao == "faltando"
        for t in i.tipos_aceitos
    }
    esperadas = _supressoes_de_item()
    # toda supressão de item aparece como grupo faltando que aceita o tipo suprimido
    assert esperadas <= faltando
    # e nenhum grupo faltando fica sem supressão por trás (precisão)
    grupos = {
        (dossie, i.alvo, i.tipos_aceitos)
        for dossie, c in todos.items()
        for i in c.itens
        if i.origem == "patrimonio" and i.situacao == "faltando"
    }
    for dossie, alvo, tipos in grupos:
        assert any((dossie, alvo, t) in esperadas for t in tipos), (dossie, alvo, tipos)


def test_documento_criado_aparece_recebido_ou_de_outro_ano(todos: dict[str, Any]) -> None:
    periodo = _periodo_divergente()
    for dossie, alvo, tipo in sorted(_documentos_criados()):
        grupos = [i for i in todos[dossie].itens if i.alvo == alvo and tipo in i.tipos_aceitos]
        assert grupos, (dossie, alvo, tipo)
        esperado = "outro_ano" if (dossie, alvo) in periodo else "recebido"
        # um grupo de alternativos atendido por outro documento do ano também vale
        assert any(g.situacao in (esperado, "recebido") for g in grupos), (dossie, alvo, tipo)
    for dossie, alvo in periodo:
        assert any(i.situacao == "outro_ano" for i in todos[dossie].itens if i.alvo == alvo), (
            dossie,
            alvo,
        )


def test_condicional_de_alteracao_societaria_cita_o_movimento(
    todos: dict[str, Any],
) -> None:
    beta = [
        i
        for i in todos["SINT-CT-001"].itens
        if i.alvo == "ItemPatrimonial:SINT-CT-001/quotas-beta"
        and i.condicao == "houve alteração societária no ano"
    ]
    (ato,) = beta
    assert (ato.exigido, ato.situacao) == (True, "faltando")
    assert any(r.startswith("Movimento:") for r in ato.refs)


def test_ecac_os_darfs_seguem_a_v03_e_as_fontes_esperam_a_v01(
    todos: dict[str, Any],
) -> None:
    darfs = {
        (dossie, i.alvo): i.situacao
        for dossie, c in todos.items()
        for i in c.itens
        if i.origem == "ecac" and i.tipo == "imposto_pago_darf"
    }
    casos = {(c["dossie"], c["alvo"]): c["situacao"] for c in GABARITO_ECAC["casos"]}
    for chave, situacao in darfs.items():
        esperado = casos.get(chave)
        if esperado == "pendente":
            assert situacao == "faltando", chave
        elif esperado == "inconclusivo":
            assert situacao == "a_conferir", chave
        else:
            assert situacao == "recebido", chave
    faltando_ecac = {k for k, s in darfs.items() if s == "faltando"}
    assert faltando_ecac == {
        (c["dossie"], c["alvo"])
        for c in GABARITO_ECAC["casos"]
        if c["verificacao"] == "V03" and c["situacao"] == "pendente"
    }
    fontes = [
        i
        for c in todos.values()
        for i in c.itens
        if i.origem == "ecac" and i.tipo == "rendimento_tributavel_pj"
    ]
    assert fontes
    if "V01" not in checklist.REGRAS:
        assert {i.situacao for i in fontes} == {"a_conferir"}  # a V01 ainda não existe


def test_checklist_sem_cpf(todos: dict[str, Any]) -> None:
    texto = "".join(c.model_dump_json() for c in todos.values())
    assert "cpf:" not in texto.lower()
