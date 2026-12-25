"""Notificação de verdade do Neo4j 5 passa pelo log com só os campos seguros (#44)."""

import json

import pytest
from neo4j import AsyncGraphDatabase

from irpf_ai.core.logging import configure_logging
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

LITERAL = "marcador-literal-da-consulta-de-teste"
VALOR = "marcador-de-parametro-de-teste"


async def test_propriedade_inexistente_vira_evento_sem_a_consulta(
    neo4j_conn: Neo4jConn, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(level="DEBUG", json_logs=True)  # nome inexistente só sai em DEBUG
    async with AsyncGraphDatabase.driver(
        neo4j_conn.uri, auth=(neo4j_conn.username, neo4j_conn.password)
    ) as driver:
        await driver.execute_query(
            "MATCH (n:TesteNotificacaoLog) WHERE n.propriedade_que_nao_existe_44 = $valor "
            f"RETURN '{LITERAL}' AS x",
            {"valor": VALOR},
            database_="neo4j",
        )

    out = capsys.readouterr().out
    eventos = [json.loads(linha) for linha in out.splitlines() if linha.startswith("{")]
    notificacoes = [e for e in eventos if e.get("logger") == "neo4j.notifications"]
    assert notificacoes, "o servidor não mandou a notificação de propriedade desconhecida"
    assert {e["event"] for e in notificacoes} == {"neo4j_notificacao"}
    propriedade = [e for e in notificacoes if "propriedade_que_nao_existe_44" in
                   e.get("neo4j_descricao", "")]  # fmt: skip
    assert propriedade
    assert propriedade[0]["neo4j_gql_status"]
    assert propriedade[0]["level"] == "debug"
    assert "neo4j_linha" in propriedade[0]
    assert LITERAL not in out
    assert VALOR not in out
    assert "MATCH" not in out


@pytest.mark.parametrize("json_logs", [True, False])
async def test_produto_cartesiano_com_literal_nao_leva_o_padrao_ao_log(
    neo4j_conn: Neo4jConn, capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    """Revisão do Lince no #160: a descrição do 03N90 traz o padrão da consulta com o literal.
    Fora da lista fechada, sai o status sem a descrição, em JSON e no console."""
    configure_logging(level="INFO", json_logs=json_logs)
    async with AsyncGraphDatabase.driver(
        neo4j_conn.uri, auth=(neo4j_conn.username, neo4j_conn.password)
    ) as driver:
        await driver.execute_query(
            f"EXPLAIN MATCH (n {{k: '{LITERAL}'}}), (m {{k: $valor}}) RETURN n, m",
            {"valor": VALOR},
            database_="neo4j",
        )

    out = capsys.readouterr().out
    assert LITERAL not in out
    assert VALOR not in out
    assert "$valor" not in out
    # A mesma consulta gera também o 01N52 (`k` não existe), da lista fechada, com descrição.
    cartesiano = [linha for linha in out.splitlines() if "03N90" in linha]
    assert cartesiano, "o servidor não mandou o 03N90"
    for linha in cartesiano:
        assert "neo4j_descricao" not in linha
        assert "cartesian" not in linha.lower()


async def test_propriedade_inexistente_nao_sai_em_info(
    neo4j_conn: Neo4jConn, capsys: pytest.CaptureFixture[str]
) -> None:
    """O ruído de staging: leitura de propriedade que ainda não existe no banco. Em INFO, o
    01N52 do servidor não vira linha de log."""
    configure_logging(level="INFO", json_logs=True)
    async with AsyncGraphDatabase.driver(
        neo4j_conn.uri, auth=(neo4j_conn.username, neo4j_conn.password)
    ) as driver:
        await driver.execute_query(
            "MATCH (n:TesteNotificacaoLog) RETURN n.propriedade_que_nao_existe_ruido AS x",
            database_="neo4j",
        )

    out = capsys.readouterr().out
    assert "propriedade_que_nao_existe_ruido" not in out
    assert "01N52" not in out
