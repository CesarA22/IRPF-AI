"""Taxonomia do Classificador (#92) lida de um Neo4j 5 real com o seed carregado.

O seed é global; por isso o teste usa o Neo4j exclusivo do módulo (ver test_carga_seed).
"""

from __future__ import annotations

import copy
from collections.abc import Iterator

import pytest
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase

from irpf_ai.agents.classificador import taxonomia
from irpf_ai.agents.classificador.classificador import SEM_SECAO, Classificador
from irpf_ai.agents.classificador.modelos import DocumentoParaClassificar
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")  # banco exclusivo deste módulo
        yield d


async def test_taxonomia_do_grafo_igual_a_do_seed_com_pasta(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    seed = carregar_seed(DIR_PADRAO)
    pastas = {"TD-DARF": "P-TESTE-DARF"}  # inventada: a estrutura real fica no seed privado
    executar(
        copy.deepcopy(plano_seed(seed, "development", pastas)),
        uri=neo4j_exclusivo.uri,
        usuario=neo4j_exclusivo.username,
        senha=neo4j_exclusivo.password,
        banco="neo4j",
    )
    # Uma relação proposta e um tipo proposto ficam fora da taxonomia.
    driver.execute_query(
        "MATCH (td:TipoDocumento {codigo: 'TD-IPTU'}), (s:SecaoDeclaracao {numero: 13}) "
        "CREATE (td)-[:SUBSIDIA {status: 'proposto', origem: 'llm'}]->(s)"
    )
    driver.execute_query(
        "CREATE (:TipoDocumento:Normativo {codigo: 'TD-PROPOSTO', nome: 'x', status: 'proposto'})"
    )
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    grafo = GraphClient(
        AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth),
        database="neo4j",
        query_timeout_s=10,
    )
    try:
        do_grafo = await taxonomia.do_grafo(grafo)
    finally:
        await grafo.close()
    do_seed = taxonomia.de_seed(seed, pastas)
    assert do_grafo == do_seed
    assert do_grafo.tipos["TD-DARF"].pasta == "P-TESTE-DARF"
    assert do_grafo.tipos["TD-IPTU"].secoes == (11,)
    assert "TD-PROPOSTO" not in do_grafo.tipos
    assert do_grafo.fora_do_escopo == frozenset({14})


async def test_tipo_sem_secao_aprovada_no_grafo_e_abstencao(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    """SUBSIDIA proposto (TD-IPTU, só seção 11) e seção rejeitada (14, a única da atividade
    rural): o tipo continua na taxonomia, sem seção, e a proposta vira abstenção."""
    seed = carregar_seed(DIR_PADRAO)
    executar(
        copy.deepcopy(plano_seed(seed, "development")),
        uri=neo4j_exclusivo.uri,
        usuario=neo4j_exclusivo.username,
        senha=neo4j_exclusivo.password,
        banco="neo4j",
    )
    driver.execute_query(
        "MATCH (:TipoDocumento {codigo: 'TD-IPTU'})-[r:SUBSIDIA]->() SET r.status = 'proposto'"
    )
    driver.execute_query("MATCH (s:SecaoDeclaracao {numero: 14}) SET s.status = 'rejeitado'")
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    grafo = GraphClient(
        AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth),
        database="neo4j",
        query_timeout_s=10,
    )
    try:
        tax = await taxonomia.do_grafo(grafo)
    finally:
        await grafo.close()
    assert tax.tipos["TD-IPTU"].secoes == ()
    assert tax.tipos["TD-DOCUMENTO-ATIVIDADE-RURAL"].secoes == ()
    classificador = Classificador(tax)
    for texto, codigo in (
        ("Carnê do IPTU 2025", "TD-IPTU"),
        ("Livro caixa da atividade rural", "TD-DOCUMENTO-ATIVIDADE-RURAL"),
    ):
        c = classificador.classificar(DocumentoParaClassificar(id="d", paginas=(texto,)))
        assert c.abstencao == SEM_SECAO
        assert c.candidatos == (codigo,)
        assert c.secoes == ()
