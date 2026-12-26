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

from irpf_ai.pipelines.carga import No, Rel, comandos_merge, plano
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, Seed, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn
from tests.integration.test_classificacao_grafo import _em_paralelo

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def exclusivo(neo4j_exclusivo: Neo4jConn) -> Neo4jConn:
    return neo4j_exclusivo


@pytest.fixture
def driver(exclusivo: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(exclusivo.uri, auth=(exclusivo.username, exclusivo.password)) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")  # banco exclusivo deste módulo
        yield d


def _carregar(conn: Neo4jConn, seed: Seed, so: str = "") -> Any:
    """``so``: apenas os comandos com este trecho."""
    plano = plano_seed(seed, "development")
    plano["comandos"] = [c for c in plano["comandos"] if so in c["cypher"]]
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
        "MATCH (:Dispositivo {id: 'ext:dispositivo'})-[p:PERTENCE_A]->(f:Fonte {id: 'ext:fonte-legislacao'}) "
        "RETURN count(p) AS n, collect(f.status_declarado) + collect(p.status_declarado) AS declarado",
    )
    assert (r["n"], r["declarado"]) == (1, [])  # o que o YAML declara é só sobre o que é do seed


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
    # de volta ao seed: a marca volta, o estado "retirado" some e vale o status declarado agora,
    # e não a decisão sobre o que saiu
    driver.execute_query("MATCH (f:Fonte {id: 'cp:manual-interno'}) SET f.status = 'rejeitado'")
    _carregar(exclusivo, seed)
    r = _um(
        driver,
        "MATCH (f:Fonte {id: 'cp:manual-interno'}) RETURN f.carga AS carga, "
        "f.retirado_do_seed AS retirado, f.status AS status",
    )
    assert (r["carga"], r["retirado"], r["status"]) == ("seed-nucleo", None, "aprovado")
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


# ------------------------------------------- a recarga não desfaz a decisão do consultor (#219)

_NO = "[l IN labels(n) WHERE l <> 'Normativo'][0] + ':' + coalesce(n.codigo, n.id, '' + n.numero)"
_REL = "a.codigo + ' ' + type(r) + ' ' + coalesce(b.codigo, '' + b.numero)"
PROPOSTA = "V15 CONFRONTA TD-DEMONSTRACOES-CONTROLADA"
# Uma decisão sobre cada tipo de nó e de relação do seed.
DECISOES = {
    "SecaoDeclaracao:14": "rejeitado",
    "Fonte:rfb:manual-receita-federal": "rejeitado",
    "TipoDocumento:TD-ESCRITURA": "rejeitado",
    "TipoItem:TI-IMOVEL": "rejeitado",
    "Verificacao:V02": "rejeitado",
    "TD-ESCRITURA SUBSIDIA 13": "rejeitado",
    "TI-IMOVEL DECLARADO_EM 11": "rejeitado",
    "TI-IMOVEL EXIGE TD-ESCRITURA": "rejeitado",
    "V02 CONFRONTA TD-IPTU": "rejeitado",
    PROPOSTA: "aprovado",
}


def _status(driver: Driver) -> dict[str, str]:
    registros, _, _ = driver.execute_query(
        f"MATCH (n:Normativo) RETURN {_NO} AS ref, n.status AS status UNION ALL "
        f"MATCH (a:Normativo)-[r]->(b:Normativo) RETURN {_REL} AS ref, r.status AS status"
    )
    status = {r["ref"]: r["status"] for r in registros}
    assert len(status) == len(registros)  # nunca um segundo vínculo entre as mesmas pontas
    return status


def _decidir(driver: Driver, decisoes: dict[str, str]) -> dict[str, str]:
    """O consultor decide no grafo; devolve como todos os status devem ficar."""
    antes = _status(driver)
    assert set(decisoes) <= set(antes)
    for alvo, x, ref in (
        ("MATCH (n:Normativo)", "n", _NO),
        ("MATCH (a:Normativo)-[r]->(b:Normativo)", "r", _REL),
    ):
        driver.execute_query(
            f"{alvo} WITH {x}, {ref} AS ref WHERE ref IN keys($d) SET {x}.status = $d[ref]",
            {"d": decisoes},
        )
    return antes | decisoes


def test_a_recarga_preserva_as_decisoes_do_consultor(driver: Driver, exclusivo: Neo4jConn) -> None:
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    assert {r for r, s in _status(driver).items() if s != "aprovado"} == {PROPOSTA}
    esperado = _decidir(driver, DECISOES)
    outra_mudanca = _com_verificacao(seed, "V02", nome="Outro nome")  # não é decisão sobre a V02
    for versao in (seed, seed, outra_mudanca):
        contadores = _carregar(exclusivo, versao)["contadores"]
        assert (contadores["nodes_created"], contadores["relationships_created"]) == (0, 0)
        assert _status(driver) == esperado


@pytest.mark.parametrize(
    ("ref", "alvo", "so"),
    [
        ("TipoDocumento:TD-ESCRITURA", "(x:TipoDocumento {codigo: 'TD-ESCRITURA'})", ""),
        (
            "V02 CONFRONTA TD-IPTU",
            "(:Verificacao {codigo: 'V02'})-[x:CONFRONTA]->(:TipoDocumento {codigo: 'TD-IPTU'})",
            "[r:CONFRONTA]",
        ),
    ],
)
def test_a_decisao_tomada_durante_a_recarga_nao_se_perde(
    driver: Driver, exclusivo: Neo4jConn, ref: str, alvo: str, so: str
) -> None:
    """A recarga espera a decisão em andamento e só depois lê o status (Coruja, #256)."""
    seed = carregar_seed(DIR_PADRAO)
    _carregar(exclusivo, seed)
    esperado = _status(driver) | {ref: "rejeitado"}
    decisao = (f"MATCH {alvo} SET x.status = 'rejeitado'", dict[str, Any]())
    _em_paralelo(driver, decisao, lambda: _carregar(exclusivo, seed, so))
    assert _status(driver) == esperado


def test_a_primeira_carga_com_status_declarado_nao_muda_nenhum(
    driver: Driver, exclusivo: Neo4jConn
) -> None:
    """O grafo carregado pela versão anterior não diz o que o YAML declarava."""
    seed = carregar_seed(DIR_PADRAO)
    v15 = next(v for v in seed.verificacoes if v.codigo == "V15")
    promovido = _com_verificacao(
        seed, "V15", confronta=[*v15.confronta, *v15.confronta_propostos], confronta_propostos=[]
    )

    def grafo_da_versao_anterior() -> dict[str, str]:
        driver.execute_query("MATCH (n) DETACH DELETE n")
        _carregar(exclusivo, seed)
        driver.execute_query("MATCH (n) REMOVE n.status_declarado")
        driver.execute_query(
            "MATCH ()-[r]->() SET r.proposta_do_seed = CASE r.status WHEN 'proposto' THEN true END "
            "REMOVE r.status_declarado"
        )
        return _decidir(driver, {**DECISOES, PROPOSTA: "rejeitado"})

    esperado = grafo_da_versao_anterior()
    for _ in range(2):
        _carregar(exclusivo, seed)
        assert _status(driver) == esperado
    resto = "MATCH ()-[r]->() WHERE r.proposta_do_seed IS NOT NULL RETURN count(r) AS n"
    assert _um(driver, resto)["n"] == 0

    # se o YAML já mudou nessa carga, a mudança vale
    esperado = grafo_da_versao_anterior()
    _carregar(exclusivo, promovido)
    assert _status(driver) == {**esperado, PROPOSTA: "aprovado"}


def test_mudar_de_lista_no_yaml_muda_o_status(driver: Driver, exclusivo: Neo4jConn) -> None:
    """Promover a proposta, ou voltar a propor, é explícito e vale sobre a decisão anterior."""
    seed = carregar_seed(DIR_PADRAO)
    v15 = next(v for v in seed.verificacoes if v.codigo == "V15")
    _carregar(exclusivo, seed)
    _decidir(driver, {PROPOSTA: "rejeitado"})
    promovido = _com_verificacao(
        seed, "V15", confronta=[*v15.confronta, *v15.confronta_propostos], confronta_propostos=[]
    )
    _carregar(exclusivo, promovido)
    assert _status(driver)[PROPOSTA] == "aprovado"
    _carregar(exclusivo, seed)
    assert _status(driver)[PROPOSTA] == "proposto"
    _carregar(exclusivo, _com_verificacao(seed, "V15", confronta_propostos=[]))
    assert PROPOSTA not in _status(driver)


def test_o_status_declarado_so_vale_quando_muda(driver: Driver, exclusivo: Neo4jConn) -> None:
    """A regra da carga, para nó e relação: hoje o YAML só sabe propor um CONFRONTA."""

    def carregar(status: str) -> set[str]:
        nos = [
            No("TipoItem", "TI-X", {"codigo": "TI-X", "status": status}),
            No("TipoDocumento", "TD-X", {"codigo": "TD-X", "status": status}),
        ]
        rels = [Rel("EXIGE", ("TipoItem", "TI-X"), ("TipoDocumento", "TD-X"), {"status": status})]
        comandos = comandos_merge(nos, rels, extras={}, preservar_decisao=True)
        p = plano(comandos, ambiente="development", versao_carga="v", controle="c", varredura=[])
        executar(
            p,
            uri=exclusivo.uri,
            usuario=exclusivo.username,
            senha=exclusivo.password,
            banco="neo4j",
        )
        return set(_status(driver).values())

    assert carregar("aprovado") == {"aprovado"}
    _decidir(driver, dict.fromkeys(_status(driver), "rejeitado"))
    assert carregar("aprovado") == {"rejeitado"}
    assert carregar("proposto") == {"proposto"}
    assert carregar("aprovado") == {"aprovado"}
