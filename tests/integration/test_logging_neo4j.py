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
    configure_logging(level="INFO", json_logs=True)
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
    assert "neo4j_linha" in propriedade[0]
    assert LITERAL not in out
    assert VALOR not in out
    assert "MATCH" not in out
