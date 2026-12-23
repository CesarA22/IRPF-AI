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
from irpf_ai.pipelines.seed import CARGA, DIR_PADRAO, carregar_seed, plano_seed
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


def _ecac_por_regra(todos: dict[str, Any], tipos: tuple[str, ...]) -> dict[Any, Any]:
    return {
        (dossie, i.alvo): i
        for dossie, c in todos.items()
        for i in c.itens
        if i.origem == "ecac" and i.tipo in tipos
    }


def _confere_com_o_gabarito(itens: dict[Any, Any], verificacao: str) -> None:
    casos = {
        (c["dossie"], c["alvo"]): c["situacao"]
        for c in GABARITO_ECAC["casos"]
        if c["verificacao"] == verificacao
    }
    for chave, i in itens.items():
        esperado = casos.get(chave)
        if esperado == "pendente":
            assert i.situacao == "faltando", chave
        elif esperado == "inconclusivo":
            assert i.situacao == "a_conferir", chave
        else:
            assert i.situacao == "recebido", chave
            # recebido cita o comprovante, não só o documento do e-CAC (Coruja, #173)
            assert len(i.documentos) >= 2, chave
        assert i.status_grafo1, chave
    assert {k for k, i in itens.items() if i.situacao == "faltando"} == {
        k for k, s in casos.items() if s == "pendente"
    }


def test_ecac_os_darfs_seguem_a_v03(todos: dict[str, Any]) -> None:
    darfs = _ecac_por_regra(todos, ("imposto_pago_darf",))
    assert darfs
    _confere_com_o_gabarito(darfs, "V03")
    for i in darfs.values():
        if i.situacao == "recebido":
            assert any(r.startswith("FatoFiscal:") for r in i.refs), i.alvo


def test_ecac_as_fontes_seguem_a_v01(todos: dict[str, Any]) -> None:
    fontes = _ecac_por_regra(todos, ("rendimento_tributavel_pj", "rendimento_exclusivo_pj"))
    assert fontes
    _confere_com_o_gabarito(fontes, "V01")


def test_checklist_sem_cpf(todos: dict[str, Any]) -> None:
    texto = "".join(c.model_dump_json() for c in todos.values())
    assert "cpf:" not in texto.lower()


# ------------------------------------- casos da revisão do Coruja (#173), grafo alterado e restaurado


def _montar_com(conn: Neo4jConn, grafo: Driver, muda: str, volta: str, **params: Any) -> Any:
    grafo.execute_query(muda, params)
    try:

        async def montar() -> Any:
            auth = (conn.username, conn.password)
            g = GraphClient(
                AsyncGraphDatabase.driver(conn.uri, auth=auth), database="neo4j", query_timeout_s=10
            )
            try:
                return await checklist.montar(g, "SINT-CT-001")
            finally:
                await g.close()

        return asyncio.run(montar())
    finally:
        grafo.execute_query(volta, params)


def _darf_pendente_do_001() -> str:
    (alvo,) = [
        c["alvo"]
        for c in GABARITO_ECAC["casos"]
        if c["dossie"] == "SINT-CT-001"
        and c["verificacao"] == "V03"
        and c["situacao"] == "pendente"
    ]
    return str(alvo)


def _darfs(c: Any) -> list[Any]:
    return [i for i in c.itens if i.origem == "ecac" and i.tipo == "imposto_pago_darf"]


def _status_v03(grafo: Driver) -> str | None:
    registros, _, _ = grafo.execute_query(
        "MATCH (v:Verificacao {codigo: 'V03'}) RETURN v.status AS s"
    )
    return registros[0]["s"]


_V03 = "MATCH (v:Verificacao {codigo: 'V03'})"
_CONFRONTA = _V03 + "-[c:CONFRONTA]->(:TipoDocumento {codigo: $tipo})"


@pytest.mark.parametrize(
    ("muda", "volta", "tipo", "esperado"),
    [
        (_V03 + " SET v.status = 'rejeitado'", _V03 + " SET v.status = 'aprovado'",
         "TD-DARF", "rejeitado"),
        (_CONFRONTA + " SET c.status = 'rejeitado'", _CONFRONTA + " SET c.status = 'aprovado'",
         "TD-DARF", "rejeitado"),
        (_CONFRONTA + " SET c.status = 'rejeitado'", _CONFRONTA + " SET c.status = 'aprovado'",
         "TD-RELACAO-DARFS", "rejeitado"),
        ("MATCH (t:TipoDocumento {codigo: $tipo}) SET t.status = 'rejeitado'",
         "MATCH (t:TipoDocumento {codigo: $tipo}) SET t.status = 'aprovado'",
         "TD-RELACAO-DARFS", "rejeitado"),
        # sem o CONFRONTA do comprovante: a V03 não avalia, e o vínculo ausente é proposto
        (_CONFRONTA + " DELETE c",
         _V03 + ", (t:TipoDocumento {codigo: $tipo}) CREATE (v)-[:CONFRONTA {status: 'aprovado',"
         " origem: 'manual', carga: $carga}]->(t)",
         "TD-DARF", "proposto"),
    ],
)  # fmt: skip
def test_v03_sem_avaliacao_nao_vira_recebido_e_guarda_o_status(
    neo4j_exclusivo: Neo4jConn, grafo: Driver, muda: str, volta: str, tipo: str, esperado: str
) -> None:
    """Coruja (#173): sem avaliação da V03, a_conferir com motivo, e o status do que a
    impediu continua na linha (rodada 2)."""
    c = _montar_com(neo4j_exclusivo, grafo, muda, volta, tipo=tipo, carga=CARGA)
    assert _darfs(c)
    assert {i.situacao for i in _darfs(c)} == {"a_conferir"}
    assert {i.motivo for i in _darfs(c)} == {checklist.V03_SEM_AVALIACAO}
    assert all(esperado in i.status_grafo1 for i in _darfs(c))


def test_codigo_fora_da_v03_nao_vira_recebido(neo4j_exclusivo: Neo4jConn, grafo: Driver) -> None:
    fato = _darf_pendente_do_001().removeprefix("FatoFiscal:")
    c = _montar_com(
        neo4j_exclusivo, grafo,
        "MATCH (f:FatoFiscal {id: $id}) SET f.codigo_original = f.codigo, f.codigo = '0211'",
        "MATCH (f:FatoFiscal {id: $id}) SET f.codigo = f.codigo_original "
        "REMOVE f.codigo_original",
        id=fato,
    )  # fmt: skip
    (i,) = [i for i in _darfs(c) if i.alvo == f"FatoFiscal:{fato}"]
    assert (i.situacao, i.motivo) == ("a_conferir", checklist.DESFECHO_V03["fora_da_v03"][1])


def test_v03_proposta_sinaliza_todas_as_linhas(neo4j_exclusivo: Neo4jConn, grafo: Driver) -> None:
    c = _montar_com(
        neo4j_exclusivo, grafo,
        "MATCH (v:Verificacao {codigo: 'V03'}) SET v.status = 'proposto'",
        "MATCH (v:Verificacao {codigo: 'V03'}) SET v.status = $status",
        status=_status_v03(grafo),
    )  # fmt: skip
    assert _darfs(c)
    assert all("proposto" in i.status_grafo1 for i in _darfs(c))


def test_sem_ano_o_ato_societario_fica_a_conferir(
    neo4j_exclusivo: Neo4jConn, grafo: Driver
) -> None:
    c = _montar_com(
        neo4j_exclusivo, grafo,
        "MATCH (d:Dossie {id: 'SINT-CT-001'}) SET d.ano_original = d.ano_calendario "
        "REMOVE d.ano_calendario",
        "MATCH (d:Dossie {id: 'SINT-CT-001'}) SET d.ano_calendario = d.ano_original "
        "REMOVE d.ano_original",
    )  # fmt: skip
    (ato,) = [
        i
        for i in c.itens
        if i.alvo == "ItemPatrimonial:SINT-CT-001/quotas-beta"
        and i.condicao == "houve alteração societária no ano"
    ]
    assert (ato.exigido, ato.situacao, ato.motivo) == (None, "a_conferir", checklist.SEM_ANO)


def test_fonte_so_com_13o_entra_no_checklist(neo4j_exclusivo: Neo4jConn, grafo: Driver) -> None:
    """Coruja (#173, 4): a linha do relatório só com 13º (de uma fonte sem informe) é uma
    fonte esperada, e a V01 a avalia; sem o relatório de fontes, fica a conferir."""
    fato = "SINT-CT-001/documento/teste-checklist/linha-99-13o"
    c = _montar_com(
        neo4j_exclusivo, grafo,
        "MATCH (d:Dossie {id: 'SINT-CT-001'})<-[:INTEGRA]-(rel:Documento) "
        "WHERE coalesce(rel.tipo_codigo, rel.tipo_extraido) = 'TD-RELATORIO-FONTES-PAGADORAS' "
        "CREATE (d)-[:CONTEM]->(:FatoFiscal:Contribuinte {id: $id, "
        "natureza: 'rendimento_exclusivo_pj', codigo: '13o', valor: 1200.0, imposto: 0.0, "
        "fonte_dado: 'ecac', ano_calendario: 2026, contraparte_cnpj: '33333333000191'})"
        "-[:EXTRAIDO_DE]->(rel)",
        "MATCH (f:FatoFiscal {id: $id}) DETACH DELETE f",
        id=fato,
    )  # fmt: skip
    (i,) = [i for i in c.itens if i.alvo == f"FatoFiscal:{fato}"]
    assert (i.tipos_aceitos, i.situacao) == (("TD-INFORME-RENDIMENTOS-PJ",), "faltando")
