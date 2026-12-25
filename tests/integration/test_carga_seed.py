"""Seed do Grafo 1 num Neo4j 5 real: dono explícito, relações externas e campos retirados.

O seed é global (as chaves ``codigo``/``numero`` são únicas no banco todo): carregá-lo num
Neo4j compartilhado tomaria os nós de quem já estiver lá. Por isso estes testes sobem um
Neo4j EXCLUSIVO e descartável (testcontainers), mesmo com ``TEST_NEO4J_URI`` definido, e só
zeram esse banco. Uma sentinela no banco compartilhado confirma que ele não é tocado.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase

from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, Seed, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def exclusivo(neo4j_exclusivo: Neo4jConn) -> Neo4jConn:
    return neo4j_exclusivo


@pytest.fixture
def driver(exclusivo: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(exclusivo.uri, auth=(exclusivo.username, exclusivo.password)) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")  # banco exclusivo deste módulo
        yield d


def _carregar(conn: Neo4jConn, seed: Seed) -> Any:
    plano = plano_seed(seed, "development")
    return executar(
        copy.deepcopy(plano),
        uri=conn.uri,
        usuario=conn.username,
        senha=conn.password,
        banco="neo4j",
    )


def _um(driver: Driver, cypher: str, params: dict[str, Any] | None = None) -> Any:
    registros, _, _ = driver.execute_query(cypher, params or {})
    return registros[0]


def test_varredura_nao_toca_fonte_manual_de_outra_carga(
    driver: Driver, exclusivo: Neo4jConn
) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    driver.execute_query(
        "CREATE (f:Fonte:Normativo {id: 'ext:fonte-legislacao', origem: 'manual', status: 'aprovado', versao_carga: 'outra'}) "
        "CREATE (d:Dispositivo:Normativo {id: 'ext:dispositivo', origem: 'manual', versao_carga: 'outra'}) "
        "CREATE (d)-[:PERTENCE_A {origem: 'manual', versao_carga: 'outra'}]->(f)"
    )
    _carregar(exclusivo, seed)
    _carregar(exclusivo, seed)
    r = _um(
        driver,
        "MATCH (:Dispositivo {id: 'ext:dispositivo'})-[p:PERTENCE_A]->(f:Fonte {id: 'ext:fonte-legislacao'}) RETURN count(p) AS n",
    )
    assert r["n"] == 1


def test_no_retirado_do_seed_com_vinculo_externo_fica(driver: Driver, exclusivo: Neo4jConn) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    driver.execute_query(
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) "
        "CREATE (:Dispositivo:Normativo {id: 'ext:dispositivo', versao_carga: 'outra'})-[:PERTENCE_A {versao_carga: 'outra'}]->(f)"
    )
    sem_fonte = seed.model_copy(
        update={"fontes": [f for f in seed.fontes if f.id != "cp:manual-interno"]}
    )
    _carregar(exclusivo, sem_fonte)
    r = _um(
        driver,
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) "
        "RETURN f.carga AS carga, f.retirado_do_seed AS retirado, COUNT { (:Dispositivo)-[:PERTENCE_A]->(f) } AS vinculos",
    )
    assert r["carga"] is None
    assert r["retirado"] is not None
    assert r["vinculos"] == 1
    # de volta ao seed: a marca volta e o estado "retirado" some
    _carregar(exclusivo, seed)
    r = _um(
        driver,
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) RETURN f.carga AS carga, "
        "f.retirado_do_seed AS retirado",
    )
    assert (r["carga"], r["retirado"]) == ("seed-nucleo", None)
    _carregar(exclusivo, sem_fonte)
    # nó retirado sem vínculo externo sai de vez
    sem_secao = sem_fonte.model_copy(
        update={"fontes": [f for f in sem_fonte.fontes if f.id != "rfb:manual-receita-federal"]}
    )
    _carregar(exclusivo, sem_secao)
    assert (
        _um(driver, "MATCH (f:Fonte {id: 'rfb:manual-receita-federal'}) RETURN count(f) AS n")["n"]
        == 0
    )


def test_condicao_retirada_do_yaml_sai_do_grafo(driver: Driver, exclusivo: Neo4jConn) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    consulta = "MATCH (:TipoItem {codigo: 'TI-PARTICIPACAO-SOCIETARIA'})-[e:EXIGE]->(:TipoDocumento {codigo: 'TD-ATO-SOCIETARIO'}) RETURN e.condicao AS c"
    assert _um(driver, consulta)["c"] is not None
    exige = [
        e.model_copy(
            update={"documentos": [d.model_copy(update={"condicao": None}) for d in e.documentos]}
        )
        for e in seed.exige
    ]
    incondicional = seed.model_copy(update={"exige": exige})
    _carregar(exclusivo, incondicional)
    segunda = _carregar(exclusivo, incondicional)
    assert _um(driver, consulta)["c"] is None
    assert segunda["contadores"]["relationships_created"] == 0
    assert segunda["contadores"]["relationships_deleted"] == 0


def _com_verificacao(seed: Seed, codigo: str, **campos: Any) -> Seed:
    vs = [v.model_copy(update=campos) if v.codigo == codigo else v for v in seed.verificacoes]
    return seed.model_copy(update={"verificacoes": vs})


@pytest.mark.parametrize("decisao", ["aprovado", "rejeitado"])
def test_recarga_preserva_a_decisao_do_consultor_sobre_a_proposta(
    driver: Driver, exclusivo: Neo4jConn, decisao: str
) -> None:
    """Revisão do Coruja no #218 (item 4): o CONFRONTA proposto nasce ``proposto``; decidido pelo
    consultor, recarregar o mesmo YAML não o reabre. O seed só muda o status quando o tipo muda de
    lista: promover é explícito, e voltar a propor também."""
    seed = carregar_seed(DIR_PADRAO)
    v15 = next(v for v in seed.verificacoes if v.codigo == "V15")
    (tipo,) = v15.confronta_propostos
    par = {"v": "V15", "t": tipo}
    vinculo = "MATCH (:Verificacao {codigo: $v})-[c:CONFRONTA]->(:TipoDocumento {codigo: $t}) "

    def status() -> str:
        r = _um(driver, vinculo + "RETURN collect(c.status) AS s", par)["s"]
        assert len(r) == 1  # nunca um segundo vínculo entre as mesmas pontas
        return str(r[0])

    _carregar(exclusivo, seed)
    assert status() == "proposto"
    driver.execute_query(vinculo + "SET c.status = $d", {**par, "d": decisao})
    for _ in range(2):
        assert _carregar(exclusivo, seed)["contadores"]["relationships_created"] == 0
        assert status() == decisao
    # outra mudança no seed não é decisão sobre esta proposta
    _carregar(exclusivo, _com_verificacao(seed, "V13", nome="Outro nome"))
    assert status() == decisao

    promovido = _com_verificacao(
        seed, "V15", confronta=[*v15.confronta, tipo], confronta_propostos=[]
    )
    _carregar(exclusivo, promovido)
    assert status() == "aprovado"
    _carregar(exclusivo, seed)  # volta para a lista de propostas: precisa de nova decisão
    assert status() == "proposto"
    _carregar(exclusivo, _com_verificacao(seed, "V15", confronta_propostos=[]))
    assert _um(driver, vinculo + "RETURN count(c) AS n", par)["n"] == 0
