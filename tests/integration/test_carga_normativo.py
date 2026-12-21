"""Seed + Dispositivo/Trecho num Neo4j 5 real, exclusivo do módulo (``neo4j_exclusivo``)."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase

from irpf_ai.pipelines.carga_remota import ColisaoError, executar
from irpf_ai.pipelines.comum import Unidade
from irpf_ai.pipelines.normativo import fatiar, plano_unidades
from irpf_ai.pipelines.relatorio import plano_relatorio
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

LONGO = "001 — Pergunta?\n" + " ".join(f"Resposta parte {i} do tema." for i in range(90))


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    """Banco exclusivo do módulo (o seed e o Grafo 1 são globais): só ele é zerado."""
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        yield d


def _carregar(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(
        copy.deepcopy(plano),
        uri=conn.uri,
        usuario=conn.username,
        senha=conn.password,
        banco="neo4j",
    )


def _unidades() -> list[Unidade]:
    base = {
        "fonte_id": "rfb:manual-receita-federal",
        "tipo": "pergunta",
        "capturado_em": datetime(2026, 12, 21, tzinfo=UTC),
        "hash_origem": "h",
        "metodo": "pdf_texto",
    }
    return [
        Unidade.model_validate(
            base
            | {
                "id": "rfb:perguntao-2026:q001",
                "titulo": "Q1",
                "texto": LONGO,
                "secoes_sugeridas": [11],
            }
        ),
        Unidade.model_validate(
            base | {"id": "rfb:perguntao-2026:q002", "titulo": "Q2", "texto": "Curta."}
        ),
    ]


def test_seed_e_unidades_idempotentes_sem_tomar_a_versao_do_seed(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    with pytest.raises(ColisaoError, match="pré-requisito"):  # sem seed, nada entra
        _carregar(neo4j_exclusivo, plano_unidades(_unidades(), "development"))
    seed = plano_seed(carregar_seed(DIR_PADRAO), "development")
    _carregar(neo4j_exclusivo, seed)
    plano = plano_unidades(_unidades(), "development")
    primeira = _carregar(neo4j_exclusivo, plano)
    segunda = _carregar(neo4j_exclusivo, plano)
    trechos = len(fatiar(LONGO)) + 1
    assert primeira["contadores"]["nodes_created"] == 2 + trechos + 1  # + CargaControle
    for contador in (
        "nodes_created",
        "relationships_created",
        "nodes_deleted",
        "relationships_deleted",
    ):
        assert segunda["contadores"][contador] == 0, contador
    registros, _, _ = driver.execute_query(
        "MATCH (s:SecaoDeclaracao {numero: 11}) MATCH (f:Fonte {id: 'rfb:manual-receita-federal'}) "
        "RETURN s.versao_carga AS vs, f.versao_carga AS vf, "
        "COUNT { (:Dispositivo)-[:TRATA_DE {status: 'proposto'}]->(s) } AS trata, "
        "COUNT { (:Trecho)-[:NEXT_CHUNK]->(:Trecho) } AS proximos"
    )
    r = registros[0]
    assert (r["vs"], r["vf"]) == (seed["versao_carga"], seed["versao_carga"])
    assert (r["trata"], r["proximos"]) == (1, trechos - 1)
    # recarregar o seed não apaga Dispositivo/Trecho nem as relações com eles
    _carregar(neo4j_exclusivo, seed)
    registros, _, _ = driver.execute_query(
        "MATCH (d:Dispositivo)-[:FROM_CHUNK]->(t:Trecho) RETURN count(t) AS n"
    )
    assert registros[0]["n"] == trechos

    # o relatório lê o que a carga gravou
    resultados = _carregar(neo4j_exclusivo, plano_relatorio("development"))["resultados"]
    secao_11 = next(s for s in resultados["cobertura_secoes"] if s["numero"] == 11)
    assert secao_11["dispositivos"] == 1
    assert {"Dispositivo", "Trecho", "TipoItem"} <= {n["label"] for n in resultados["nos"]}
