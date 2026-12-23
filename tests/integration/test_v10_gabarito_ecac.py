"""Medição integrada da V10 (#132): os 8 SINT-CT com o e-CAC sintético (relações de DARFs e
comprovantes em PDF lidos pelo Extrator), contra o ``gabarito_ecac`` exato (offline, no CI).

Banco exclusivo do módulo: o seed e os sintéticos são globais.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
import yaml
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.checks.verificador.regras.v03 import V03
from irpf_ai.checks.verificador.regras.v10 import V10
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines import ecac_sinteticos as ecac
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-da-v10-ecac-" + "f" * 32)
SPEC = carregar_spec(SPEC_PADRAO)
GABARITO = yaml.safe_load(ecac.GABARITO_ECAC.read_text(encoding="utf-8"))
DOSSIES = sorted({d.id if d.id.startswith("SINT-") else f"SINT-{d.id}" for d in SPEC.dossies})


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


@pytest.fixture
async def leitor(neo4j_exclusivo: Neo4jConn, grafo: Driver) -> AsyncIterator[GraphClient]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    g = GraphClient(
        AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth),
        database="neo4j",
        query_timeout_s=10,
    )
    yield g
    await g.close()


async def _achados(regra: Any, leitor: GraphClient) -> dict[tuple[str, str], Any]:
    obtidos: dict[tuple[str, str], Any] = {}
    for dossie in DOSSIES:
        for a in await regra.avaliar(leitor, dossie):
            assert (dossie, a.alvo) not in obtidos, "um achado por alvo"
            obtidos[(dossie, a.alvo)] = a
    return obtidos


async def test_v10_bate_exatamente_com_o_gabarito_do_ecac(leitor: GraphClient) -> None:
    obtidos = await _achados(V10(), leitor)
    esperados = {
        (c["dossie"], c["alvo"]): (c["situacao"], c["tipo"])
        for c in GABARITO["casos"]
        if c["verificacao"] == "V10"
    }
    assert {k: a.situacao for k, a in obtidos.items()} == {k: s for k, (s, _) in esperados.items()}
    frases = {"atraso": "pagamento depois do vencimento", "codigo": "código divergente",
              "periodo": "período de apuração divergente", "duplicidade": "duplicidade"}  # fmt: skip
    for chave, (_, tipo) in esperados.items():
        a = obtidos[chave]
        assert frases[tipo] in a.explicacao, (chave, a.explicacao)
        assert a.status_grafo1 == ("aprovado",)
        assert len(a.documentos) >= 2  # a relação e o comprovante citados


async def test_nenhum_alvo_cai_na_v03_e_na_v10(leitor: GraphClient) -> None:
    v03, v10 = await _achados(V03(), leitor), await _achados(V10(), leitor)
    assert v10
    assert not set(v03) & set(v10)
    # o controle (pago no dia do vencimento) do SINT-CT-002 não aparece em nenhuma
    controle = [k for k in (*v03, *v10) if k[0] == "SINT-CT-002"]
    assert len(controle) == 1  # só o atraso
