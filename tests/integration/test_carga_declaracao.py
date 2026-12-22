"""Declaração (PDF sintético) → parser → plano → Neo4j 5 real, de ponta a ponta (#18).

Convive com a carga sintética do #11: cada uma só apaga o que é seu. A limpeza toca só o
sintético e o que leva a marca da declaração.
"""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines.carga_remota import ColisaoError, executar
from irpf_ai.pipelines.declaracao import parser
from irpf_ai.pipelines.declaracao.carga import (
    DONO,
    Mapeado,
    carregar_mapeamento,
    ids_sinteticos,
    mapear,
    plano_declaracao,
)
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa, de_spec
from irpf_ai.pipelines.sinteticos import (
    CONTROLE,
    SPEC_PADRAO,
    carregar_spec,
    gerar,
    plano_sintetico,
)
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-a-" + "x" * 32)
SPEC = carregar_spec(SPEC_PADRAO)
IDS = ids_sinteticos(SPEC)
MAPA = carregar_mapeamento()


def _pseudo(cpf: str) -> str:
    return pseudonimizar_cpf(cpf, CHAVE)


def _limpar(driver: Driver) -> None:
    driver.execute_query(
        "MATCH (n:Contribuinte) WHERE n.sintetico = true OR n.carga = $dono "
        "OR n.retirado_de = $dono OR n.teste_declaracao = true DETACH DELETE n",
        {"dono": DONO},
    )
    driver.execute_query(
        "MATCH (c:CargaControle) WHERE c.id = $c OR c.id STARTS WITH $d DELETE c",
        {"c": CONTROLE, "d": f"{DONO}:"},
    )


@pytest.fixture
def driver(neo4j_conn: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(neo4j_conn.uri, auth=(neo4j_conn.username, neo4j_conn.password)) as d:
        _limpar(d)
        yield d
        _limpar(d)


def _carregar(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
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


def _mapear(dec: DeclaracaoSintetica, sintetica: bool = True) -> Mapeado:
    pdf = dec.pdf()
    d = parser.extrair(pdf)
    return mapear(
        d,
        hashlib.sha256(pdf).hexdigest(),
        pseudonimizar=_pseudo,
        mapeamento=MAPA,
        sinteticos=IDS if sintetica else None,
    )


def _retrato(driver: Driver) -> tuple[Any, Any]:
    nos = _um(driver, "MATCH (n:Contribuinte) RETURN count(n) AS n")["n"]
    rels = _um(driver, "MATCH (:Contribuinte)-[r]->(:Contribuinte) RETURN count(r) AS n")["n"]
    return nos, rels


def _da_declaracao(driver: Driver) -> tuple[Any, Any]:
    nos = _um(driver, "MATCH (n:Contribuinte {carga: $d}) RETURN count(n) AS n", {"d": DONO})["n"]
    rels = _um(driver, "MATCH ()-[r {carga: $d}]->() RETURN count(r) AS n", {"d": DONO})["n"]
    return nos, rels


def test_ponta_a_ponta_idempotente_e_convive_com_o_11(
    driver: Driver, neo4j_conn: Neo4jConn
) -> None:
    sint = plano_sintetico(gerar(SPEC, _pseudo), "development")
    _carregar(neo4j_conn, sint)
    so_11 = _retrato(driver)
    decs = de_spec(SPEC)
    planos = [plano_declaracao(_mapear(decs[k]), "development") for k in ("CT-001", "CT-003")]
    for p in planos:
        _carregar(neo4j_conn, p)
    uma_vez, da_decl = _retrato(driver), _da_declaracao(driver)
    for p in planos:  # de novo: nada duplica
        _carregar(neo4j_conn, p)
    assert _retrato(driver) == uma_vez
    _carregar(neo4j_conn, sint)  # o #11 recarregado não apaga a declaração
    assert _retrato(driver) == uma_vez
    assert _da_declaracao(driver) == da_decl
    # mesmo titular nos dois dossiês: a declaração anterior vira referência de abertura
    r = _um(
        driver,
        "MATCH (p:PessoaFisica {id_sintetico: 'SINT-PF-alfa'})-[:TITULAR_DE]->(d:Dossie) "
        "RETURN collect(d.id) AS dossies, count(p) AS n",
    )
    assert sorted(r["dossies"]) == ["SINT-CT-001", "SINT-DEC-2026-alfa"]
    abertura = _um(
        driver,
        "MATCH (:Dossie {id: 'SINT-DEC-2026-alfa'})<-[:INTEGRA]-(doc:Documento)"
        "-[:REFERE_SE_A]->(i:ItemPatrimonial)-[:TEM_SALDO]->(s:Saldo {data: date('2025-12-31')}) "
        "MATCH (s)-[e:EXTRAIDO_DE]->(doc) "
        "WHERE i.identificador STARTS WITH 'Conta corrente' "
        "RETURN s.valor AS valor, s.fonte_dado AS fonte, e.pagina AS pagina, e.confianca AS c",
    )
    assert (abertura["valor"], abertura["fonte"], abertura["c"]) == (62400.0, "declaracao", 1.0)
    assert abertura["pagina"] >= 1
    # e a declaração recarregada não mexe no #11
    assert so_11[0] < uma_vez[0]
    assert _um(driver, "MATCH (n:Contribuinte {sintetico: true}) WHERE n.carga IS NULL "
                       "RETURN count(n) AS n")["n"] == so_11[0]  # fmt: skip


def test_bem_retirado_sai_mas_vinculo_externo_fica_e_reinclusao_restaura(
    driver: Driver, neo4j_conn: Neo4jConn
) -> None:
    dec = de_spec(SPEC)["CT-001"]
    m = _mapear(dec)
    _carregar(neo4j_conn, plano_declaracao(m, "development"))
    itens = {n.props["identificador"]: n.chave for n in m.nos if n.label == "ItemPatrimonial"}
    conta = next(v for k, v in itens.items() if k.startswith("Conta corrente"))
    imovel = next(v for k, v in itens.items() if k.startswith("Apartamento"))
    driver.execute_query(  # vínculo de outra carga (ex.: documento do cliente)
        "MATCH (i:ItemPatrimonial {id: $i}) "
        "CREATE (:Documento:Contribuinte {hash: 'externo-teste', teste_declaracao: true})"
        "-[:REFERE_SE_A]->(i)",
        {"i": imovel},
    )
    sem_dois = copy.deepcopy(dec)
    sem_dois.bens = [b for b in dec.bens if not b[2].startswith(("Conta corrente", "Apartamento"))]
    _carregar(neo4j_conn, plano_declaracao(_mapear(sem_dois), "development"))
    assert _um(driver, "MATCH (n) WHERE n.id STARTS WITH $i RETURN count(n) AS n",
               {"i": conta})["n"] == 0  # fmt: skip
    r = _um(
        driver,
        "MATCH (i:ItemPatrimonial {id: $i}) RETURN i.carga AS carga, i.retirado_de AS de, "
        "COUNT { (i)-[:TEM_SALDO]->() } AS saldos, COUNT { (i)--() } AS rels",
        {"i": imovel},
    )
    assert (r["carga"], r["de"], r["saldos"], r["rels"]) == (None, DONO, 0, 1)
    outros = [v for k, v in itens.items() if v not in (conta, imovel)]
    assert _um(driver, "MATCH (i:ItemPatrimonial {carga: $d}) WHERE i.id IN $ids "
                       "RETURN count(i) AS n", {"d": DONO, "ids": outros})["n"] == len(outros)  # fmt: skip
    _carregar(neo4j_conn, plano_declaracao(m, "development"))  # reinclusão
    r = _um(
        driver,
        "MATCH (i:ItemPatrimonial {id: $i}) RETURN i.carga AS carga, i.retirado_de AS de, "
        "i.retirado_da_carga AS rc, COUNT { (i)-[:TEM_SALDO]->() } AS saldos",
        {"i": imovel},
    )
    assert (r["carga"], r["de"], r["rc"], r["saldos"]) == (DONO, None, None, 2)


def test_documento_de_outra_origem_aborta_sem_gravar(driver: Driver, neo4j_conn: Neo4jConn) -> None:
    m = _mapear(completa(), sintetica=False)
    driver.execute_query(  # o mesmo PDF já entrou por outra via (ex.: ingestão)
        "CREATE (:Documento:Contribuinte {hash: $h, teste_declaracao: true, tipo_codigo: 'X'})",
        {"h": m.documento},
    )
    with pytest.raises(ColisaoError, match="Documento de outra origem"):
        _carregar(neo4j_conn, plano_declaracao(m, "development"))
    assert _um(driver, "MATCH (d:Documento {hash: $h}) RETURN d.tipo_codigo AS t",
               {"h": m.documento})["t"] == "X"  # fmt: skip
    assert _da_declaracao(driver) == (0, 0)


def test_sintetico_com_pessoa_real_de_mesmo_pseudonimo_aborta(
    driver: Driver, neo4j_conn: Neo4jConn
) -> None:
    m = _mapear(de_spec(SPEC)["CT-001"])
    titular = next(n for n in m.compartilhados if n.chave == "SINT-PF-alfa")
    driver.execute_query(
        "CREATE (:PessoaFisica:Contribuinte {id_pseudonimo: $p, teste_declaracao: true})",
        {"p": titular.props["id_pseudonimo"]},
    )
    with pytest.raises(ColisaoError, match="real ou sintético"):
        _carregar(neo4j_conn, plano_declaracao(m, "development"))
    assert _da_declaracao(driver) == (0, 0)
