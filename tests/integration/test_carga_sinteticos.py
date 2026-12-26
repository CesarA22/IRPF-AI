"""Carga dos dossiês sintéticos num Neo4j 5 real.

A carga apaga por desenho todos os nós ``sintetico = true`` antes de gravar: o módulo roda no
Neo4j exclusivo (``neo4j_exclusivo``), nunca no de ``TEST_NEO4J_URI``, que pode ser compartilhado
e ter os sintéticos da demo (#289). A limpeza toca SÓ o escopo desta carga (nós
``sintetico = true`` e o próprio ``CargaControle``), e um nó sentinela alheio precisa
sobreviver a tudo.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines.carga_remota import ColisaoError, executar
from irpf_ai.pipelines.sinteticos import (
    CONTROLE,
    SPEC_PADRAO,
    carregar_spec,
    gerar,
    plano_sintetico,
)
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE_A = SecretStr("chave-de-teste-a-" + "x" * 32)
CHAVE_B = SecretStr("chave-de-teste-b-" + "y" * 32)


def _pseudo(chave: SecretStr) -> Any:
    return lambda cpf: pseudonimizar_cpf(cpf, chave)


def _limpar_escopo(driver: Driver) -> None:
    driver.execute_query("MATCH (n:Contribuinte {sintetico: true}) DETACH DELETE n")
    driver.execute_query("MATCH (c:CargaControle {id: $id}) DELETE c", {"id": CONTROLE})


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(
        neo4j_exclusivo.uri, auth=(neo4j_exclusivo.username, neo4j_exclusivo.password)
    ) as d:
        _limpar_escopo(d)
        yield d
        _limpar_escopo(d)


@pytest.fixture
def sentinela(driver: Driver) -> Iterator[str]:
    """Nó real (não sintético) que nenhuma carga ou limpeza sintética pode tocar."""
    marca = f"sentinela-{uuid.uuid4()}"
    driver.execute_query("CREATE (:Dossie:Contribuinte {id: $id, marca: $id})", {"id": marca})
    yield marca
    driver.execute_query("MATCH (n:Dossie {id: $id}) DETACH DELETE n", {"id": marca})


def _carregar(neo4j_exclusivo: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(
        copy.deepcopy(plano),
        uri=neo4j_exclusivo.uri,
        usuario=neo4j_exclusivo.username,
        senha=neo4j_exclusivo.password,
        banco="neo4j",
    )


def _um(driver: Driver, cypher: str, params: dict[str, Any] | None = None) -> Any:
    registros, _, _ = driver.execute_query(cypher, params or {})
    return registros[0]


def _sentinela_intacta(driver: Driver, marca: str) -> bool:
    r = _um(driver, "MATCH (n:Dossie {id: $id}) RETURN count(n) AS n, n.marca AS m", {"id": marca})
    return bool(r["n"] == 1 and r["m"] == marca)


def test_troca_de_chave_nao_duplica_e_terceira_execucao_nao_muda_nada(
    driver: Driver, neo4j_exclusivo: Neo4jConn, sentinela: str
) -> None:
    spec = carregar_spec(SPEC_PADRAO)
    com_a = gerar(spec, _pseudo(CHAVE_A))
    com_b = gerar(spec, _pseudo(CHAVE_B))
    pessoas = len(spec.pessoas)

    primeira = _carregar(neo4j_exclusivo, plano_sintetico(com_a, "development"))
    assert primeira["contadores"]["nodes_created"] == len(com_a.nos) + 1  # + CargaControle
    assert primeira["contadores"]["relationships_created"] == len(com_a.rels)

    _carregar(neo4j_exclusivo, plano_sintetico(com_b, "development"))  # chave rotacionada
    terceira = _carregar(neo4j_exclusivo, plano_sintetico(com_b, "development"))
    for contador in (
        "nodes_created",
        "relationships_created",
        "nodes_deleted",
        "relationships_deleted",
    ):
        assert terceira["contadores"][contador] == 0, contador

    r = _um(
        driver,
        "MATCH (p:PessoaFisica {sintetico: true}) "
        "RETURN count(p) AS pessoas, collect(p.id_pseudonimo) AS pseudonimos, "
        "COUNT { MATCH (:PessoaFisica {sintetico: true})-[:TITULAR_DE]->() } AS titulares",
    )
    esperados_b = {n.props["id_pseudonimo"] for n in com_b.nos if n.label == "PessoaFisica"}
    assert (r["pessoas"], r["titulares"]) == (pessoas, len(spec.dossies))
    assert set(r["pseudonimos"]) == esperados_b
    assert _um(driver, "MATCH (n:Contribuinte {sintetico: true}) RETURN count(n) AS n")["n"] == len(
        com_b.nos
    )

    # Datas como DATE e o C5 do Sinapse: ativos do dossiê em 31/12, custo, declaração, BRL
    total = _um(
        driver,
        "MATCH (d:Dossie {id: 'SINT-CT-001'})<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)"
        "-[:POSSUI]->(i:ItemPatrimonial {natureza: 'ativo'})-[:TEM_SALDO]->(s:Saldo) "
        "WHERE s.data = date({year: d.ano_calendario, month: 12, day: 31}) "
        "AND s.base = 'custo' AND s.fonte_dado = 'declaracao' AND s.moeda = 'BRL' "
        "RETURN sum(s.valor) AS total",
    )["total"]
    assert total == pytest.approx(150000.00 + 78150.40 + 850000.00)

    # Mudou a especificação (saiu o último dossiê): a nova versão varre o que saiu
    menor = spec.model_copy(update={"dossies": spec.dossies[:-1]})
    _carregar(neo4j_exclusivo, plano_sintetico(gerar(menor, _pseudo(CHAVE_B)), "development"))
    ultimo = f"SINT-{spec.dossies[-1].id}/"
    r = _um(
        driver,
        "MATCH (d:Dossie {sintetico: true}) RETURN count(d) AS dossies, "
        "COUNT { MATCH (i:ItemPatrimonial) WHERE i.id STARTS WITH $p } AS itens_que_sairam",
        {"p": ultimo},
    )
    assert (r["dossies"], r["itens_que_sairam"]) == (len(spec.dossies) - 1, 0)
    assert _sentinela_intacta(driver, sentinela)


def test_colisao_com_no_real_aborta_sem_gravar_nada(
    driver: Driver, neo4j_exclusivo: Neo4jConn, sentinela: str
) -> None:
    driver.execute_query(
        "CREATE (:Dossie:Contribuinte {id: 'SINT-CT-001', sintetico: false, origem: 'real'})"
    )
    try:
        gerado = gerar(carregar_spec(SPEC_PADRAO), _pseudo(CHAVE_A))
        with pytest.raises(ColisaoError, match=r"Dossie\.id"):
            _carregar(neo4j_exclusivo, plano_sintetico(gerado, "development"))
        real = _um(driver, "MATCH (d:Dossie {id: 'SINT-CT-001'}) RETURN d")["d"]
        assert dict(real) == {"id": "SINT-CT-001", "sintetico": False, "origem": "real"}
        assert (
            _um(driver, "MATCH (n:Contribuinte {sintetico: true}) RETURN count(n) AS n")["n"] == 0
        )
        assert (
            _um(driver, "MATCH (c:CargaControle {id: $id}) RETURN count(c) AS n", {"id": CONTROLE})[
                "n"
            ]
            == 0
        )
        assert _sentinela_intacta(driver, sentinela)
    finally:
        driver.execute_query("MATCH (d:Dossie {id: 'SINT-CT-001', origem: 'real'}) DELETE d")
