"""Migrações do Neo4j contra um servidor real.

O reset apaga o grafo inteiro e todos os índices e constraints: roda só no Neo4j exclusivo do módulo
(`neo4j_exclusivo`), nunca no de `TEST_NEO4J_URI`, que pode ser compartilhado (#289).
"""

from collections.abc import AsyncIterator

import pytest
from neo4j import AsyncManagedTransaction
from neo4j.exceptions import ClientError, ConstraintError

from irpf_ai.core.config import Settings
from irpf_ai.core.logging import configure_logging
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import (
    MIGRATIONS,
    MigrationChecksumError,
    MigrationContext,
    MigrationSchemaError,
    apply_migrations,
    migration_status,
)
from tests.conftest import TEST_ENV
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CTX = MigrationContext(embedding_dimensions=1536)

CONSTRAINTS = {
    "schema_migration_version",
    "secao_numero",
    "tipo_documento_codigo",
    "tipo_item_codigo",
    "verificacao_codigo",
    "fonte_id",
    "dispositivo_id",
    "interpretacao_id",
    "trecho_id",
    "dossie_id",
    "pessoa_fisica_id_pseudonimo",
    "pessoa_juridica_cnpj",
    "documento_hash",
    "item_patrimonial_id",
    "saldo_id",
    "movimento_id",
    "fato_fiscal_id",
    "apontamento_id",
}
VECTOR_INDEXES = {"trecho_embedding", "tipo_documento_embedding", "tipo_item_embedding"}


async def _reset(client: GraphClient) -> None:
    await client.write("MATCH (n) DETACH DELETE n")
    for record in await client.read("SHOW CONSTRAINTS YIELD name RETURN name"):
        await client.write("DROP CONSTRAINT $name IF EXISTS", {"name": record["name"]})
    for record in await client.read(
        "SHOW INDEXES YIELD name, type WHERE type <> 'LOOKUP' RETURN name"
    ):
        await client.write("DROP INDEX $name IF EXISTS", {"name": record["name"]})


@pytest.fixture
async def graph(neo4j_exclusivo: Neo4jConn) -> AsyncIterator[GraphClient]:
    valores = {
        **TEST_ENV,
        "neo4j_uri": neo4j_exclusivo.uri,
        "neo4j_username": neo4j_exclusivo.username,
        "neo4j_password": neo4j_exclusivo.password,
    }
    client = GraphClient.from_settings(Settings(_env_file=None, **valores))  # type: ignore[arg-type]
    await _reset(client)
    try:
        yield client
    finally:
        await _reset(client)
        await client.close()


async def test_aplicar_duas_vezes_nao_falha_nem_duplica(graph: GraphClient) -> None:
    assert await apply_migrations(graph, CTX) == [m.version for m in MIGRATIONS]
    assert await apply_migrations(graph, CTX) == []

    records = await graph.read("MATCH (m:SchemaMigration) RETURN m.version AS v, m.name AS n")
    assert sorted((r["v"], r["n"]) for r in records) == [(1, "schema_inicial")]
    status = await migration_status(graph, CTX)
    assert all(s.applied for s in status)


async def test_schema_criado(graph: GraphClient) -> None:
    await apply_migrations(graph, CTX)

    constraints = {r["name"] for r in await graph.read("SHOW CONSTRAINTS YIELD name RETURN name")}
    assert constraints >= CONSTRAINTS

    indexes = {
        r["name"]: r
        for r in await graph.read(
            "SHOW INDEXES YIELD name, type, state, labelsOrTypes, properties, options "
            "RETURN name, type, state, labelsOrTypes, properties, options"
        )
    }
    for name in VECTOR_INDEXES:
        assert indexes[name]["type"] == "VECTOR"
        assert indexes[name]["state"] == "ONLINE"
        config = indexes[name]["options"]["indexConfig"]
        assert config["vector.dimensions"] == 1536
        assert config["vector.similarity_function"].lower() == "cosine"
    fulltext = indexes["trecho_texto"]
    assert fulltext["type"] == "FULLTEXT"
    assert fulltext["options"]["indexConfig"]["fulltext.analyzer"] == "brazilian"
    for name in ("dispositivo_referencia", "normativo_status", "documento_tipo_codigo"):
        assert indexes[name]["type"] == "RANGE"


async def test_chave_unica_e_garantida(graph: GraphClient) -> None:
    await apply_migrations(graph, CTX)
    await graph.write("CREATE (:Dossie:Contribuinte {id: 'dossie-sintetico-1'})")

    with pytest.raises(ConstraintError):
        await graph.write("CREATE (:Dossie:Contribuinte {id: 'dossie-sintetico-1'})")


async def test_migracao_alterada_depois_de_aplicada_e_erro(graph: GraphClient) -> None:
    await apply_migrations(graph, CTX)

    with pytest.raises(MigrationChecksumError):
        await apply_migrations(graph, MigrationContext(embedding_dimensions=768))


async def test_busca_vetorial_e_fulltext_funcionam(graph: GraphClient) -> None:
    await apply_migrations(graph, CTX)
    embedding = [0.0] * 1536
    embedding[0] = 1.0
    await graph.write(
        "CREATE (:Trecho:Normativo {id: 't1', texto: 'Código de receita 0561 do DARF', "
        "embedding: $embedding, status: 'aprovado'})",
        {"embedding": embedding},
    )
    await graph.write("CALL db.awaitIndexes(60)")

    vetorial = await graph.read(
        "CALL db.index.vector.queryNodes('trecho_embedding', 1, $q) YIELD node, score "
        "RETURN node.id AS id, score",
        {"q": embedding},
    )
    assert vetorial[0]["id"] == "t1"
    texto = await graph.read(
        "CALL db.index.fulltext.queryNodes('trecho_texto', $q) YIELD node RETURN node.id AS id",
        {"q": "0561"},
    )
    assert [r["id"] for r in texto] == ["t1"]


async def test_leitura_recusa_escrita(graph: GraphClient) -> None:
    with pytest.raises(ClientError):
        await graph.read("CREATE (:Dossie:Contribuinte {id: 'nao-deveria-gravar'})")

    async def criar(tx: AsyncManagedTransaction) -> None:
        await tx.run("CREATE (:Dossie:Contribuinte {id: 'nem-assim'})")

    async with graph.read_session() as session:
        with pytest.raises(ClientError):
            await session.execute_read(criar)

    records = await graph.read("MATCH (n:Dossie) RETURN count(n) AS c")
    assert records[0]["c"] == 0


# ------------------------------------------------- revisão do #26


async def test_status_em_banco_vazio_so_le(graph: GraphClient) -> None:
    status = await migration_status(graph, CTX)

    assert [s.applied for s in status] == [False] * len(MIGRATIONS)
    constraints = await graph.read("SHOW CONSTRAINTS YIELD name RETURN name")
    assert constraints == []


async def test_retomada_com_dimensao_divergente_falha_e_nao_registra(graph: GraphClient) -> None:
    # Simula uma execução interrompida com outra dimensão: só o primeiro índice vetorial existe.
    await graph.write(
        "CREATE VECTOR INDEX trecho_embedding IF NOT EXISTS FOR (n:Trecho) ON (n.embedding) "
        "OPTIONS {indexConfig: {`vector.dimensions`: 768, `vector.similarity_function`: 'cosine'}}"
    )

    for _ in range(2):  # a execução seguinte também falha, em vez de registrar
        with pytest.raises(MigrationSchemaError, match="trecho_embedding: 768 dimensões"):
            await apply_migrations(graph, CTX)
    assert await graph.read("MATCH (m:SchemaMigration) RETURN m") == []


async def test_debug_nao_escreve_parametros_das_consultas(
    graph: GraphClient, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(level="DEBUG", json_logs=True)
    marcador = "marcador-sintetico-de-parametro"
    try:
        records = await graph.read("RETURN $texto AS texto", {"texto": marcador})
        out = capsys.readouterr().out
    finally:
        configure_logging()  # volta ao INFO: o teardown dos containers não loga em DEBUG

    assert records[0]["texto"] == marcador
    assert marcador not in out
