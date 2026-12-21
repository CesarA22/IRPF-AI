"""Serviços reais para testes de integração.

No CI os serviços (Neo4j 5, Redis 7, Postgres 16) já sobem como `services` do GitHub
Actions e chegam por `TEST_*_URL`. Localmente, sem essas variáveis, sobem via testcontainers
(precisa de Docker). Um container por sessão de testes.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from irpf_ai.core.config import Settings
from tests.conftest import TEST_ENV

NEO4J_IMAGE = "neo4j:5"
REDIS_IMAGE = "redis:7"
POSTGRES_IMAGE = "postgres:16"


@dataclass(frozen=True)
class Neo4jConn:
    uri: str
    username: str
    password: str


@pytest.fixture(scope="session")
def neo4j_conn() -> Iterator[Neo4jConn]:
    if uri := os.environ.get("TEST_NEO4J_URI"):
        yield Neo4jConn(
            uri=uri,
            username=os.environ.get("TEST_NEO4J_USERNAME", "neo4j"),
            password=os.environ["TEST_NEO4J_PASSWORD"],
        )
        return
    from testcontainers.community.neo4j import Neo4jContainer

    with Neo4jContainer(NEO4J_IMAGE) as container:
        yield Neo4jConn(
            uri=container.get_connection_url(),
            username=container.username,
            password=container.password,
        )


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    if url := os.environ.get("TEST_REDIS_URL"):
        yield url
        return
    from testcontainers.community.redis import RedisContainer

    with RedisContainer(REDIS_IMAGE) as container:
        host = container.get_container_host_ip()
        yield f"redis://{host}:{container.get_exposed_port(container.port)}/0"


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    if url := os.environ.get("TEST_POSTGRES_URL"):
        yield url
        return
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(POSTGRES_IMAGE, driver=None) as container:
        yield container.get_connection_url()


@pytest.fixture
def integration_settings(neo4j_conn: Neo4jConn, redis_url: str, postgres_url: str) -> Settings:
    """`Settings` apontando para os serviços reais desta sessão."""
    values = {
        **TEST_ENV,
        "neo4j_uri": neo4j_conn.uri,
        "neo4j_username": neo4j_conn.username,
        "neo4j_password": neo4j_conn.password,
        "redis_url": redis_url,
        "database_url": postgres_url,
    }
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def neo4j_exclusivo(neo4j_conn: Neo4jConn) -> Iterator[Neo4jConn]:
    """Neo4j descartável só do módulo, para cargas globais (seed, Grafo 1) que não dá para
    isolar num banco compartilhado. Uma sentinela no banco compartilhado (``neo4j_conn``,
    que pode vir de ``TEST_NEO4J_URI``) precisa sobreviver ao módulo inteiro."""
    import uuid

    from neo4j import GraphDatabase
    from testcontainers.community.neo4j import Neo4jContainer

    marca = f"sentinela-{uuid.uuid4()}"
    auth = (neo4j_conn.username, neo4j_conn.password)
    with GraphDatabase.driver(neo4j_conn.uri, auth=auth) as compartilhado:
        compartilhado.execute_query(
            "CREATE (f:Fonte:Normativo {id: $id, origem: 'manual', retirado_do_seed: 'x'}) "
            "CREATE (:Dispositivo:Normativo {id: $id + '-d', origem: 'manual'})"
            "-[:PERTENCE_A {origem: 'manual'}]->(f)",
            {"id": marca},
        )
        with Neo4jContainer(NEO4J_IMAGE) as container:
            conn = Neo4jConn(
                uri=container.get_connection_url(),
                username=container.username,
                password=container.password,
            )
            assert conn.uri != neo4j_conn.uri
            yield conn
        registros, _, _ = compartilhado.execute_query(
            "MATCH (:Dispositivo {id: $id + '-d'})-[p:PERTENCE_A]->(:Fonte {id: $id}) "
            "RETURN count(p) AS n",
            {"id": marca},
        )
        assert registros[0]["n"] == 1, "a sentinela do banco compartilhado foi tocada"
        compartilhado.execute_query(
            "MATCH (n) WHERE n.id IN [$id, $id + '-d'] DETACH DELETE n", {"id": marca}
        )
