"""Serviços reais para testes de integração.

No CI os serviços (Neo4j 5, Redis 7, Postgres 16) já sobem como `services` do GitHub
Actions e chegam por `TEST_*_URL`. Localmente, sem essas variáveis, sobem via testcontainers
(precisa de Docker). Um container por sessão de testes.

O serviço de `TEST_*_URL` pode ser compartilhado: um teste só apaga nele o que ele mesmo criou. O que
varre ou apaga por padrão usa o container exclusivo do módulo (`neo4j_exclusivo`, `redis_exclusivo`).
"""

import asyncio
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from redis.connection import parse_url
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from irpf_ai.core.config import Settings
from tests.conftest import SESSAO_DE_TESTE, TEST_ENV
from tests.servicos_de_teste import DESTA_MAQUINA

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


def recusar_redis_de_fora(url: str) -> None:
    """Os testes gravam e apagam chaves: `TEST_REDIS_URL` só vale para um Redis desta máquina. Quem lê a
    URL é o leitor do cliente, que é quem vai se conectar. A recusa não a repete, porque ela pode ter
    senha."""
    if parse_url(url).get("host", "localhost") not in DESTA_MAQUINA:
        pytest.fail(
            "TEST_REDIS_URL não é desta máquina, e os testes gravam e apagam chaves. Use localhost "
            "ou tire a variável, para subir um container.",
            pytrace=False,
        )


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    if url := os.environ.get("TEST_REDIS_URL"):
        recusar_redis_de_fora(url)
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


@pytest.fixture(scope="module")
def redis_exclusivo(redis_url: str) -> Iterator[str]:
    """Redis descartável só do módulo, para o que varre ou apaga por padrão, como a limpeza das escolhas
    (#284), mesmo com ``TEST_REDIS_URL`` definido. O endereço é o do container, sem nada da URL do
    compartilhado, onde uma chave com o nome que a limpeza procura precisa sobreviver ao módulo inteiro."""
    from redis import Redis
    from testcontainers.community.redis import RedisContainer

    alheia = f"irpf:llm:v1:escolha:sentinela-{uuid.uuid4().hex}"
    with Redis.from_url(redis_url) as compartilhado:
        compartilhado.set(alheia, "alheia", ex=3600)
        with RedisContainer(REDIS_IMAGE) as container:
            porta = container.get_exposed_port(container.port)
            yield f"redis://{container.get_container_host_ip()}:{porta}/9"
        assert compartilhado.getdel(alheia) == b"alheia", "o Redis compartilhado foi tocado"


def postgres_sql(
    settings: Settings, consulta: str, params: dict[str, Any] | None = None
) -> list[Any]:
    """Executa SQL com o driver do app (asyncpg), no schema das configurações, fora de um loop."""

    async def rodar() -> list[Any]:
        engine = create_async_engine(
            settings.database_url_async, connect_args=settings.postgres_connect_args
        )
        try:
            async with engine.begin() as conn:
                resultado = await conn.execute(text(consulta), params or {})
                return [tuple(linha) for linha in resultado.all()] if resultado.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(rodar())


@pytest.fixture
def postgres_isolado(integration_settings: Settings) -> Iterator[Settings]:
    """Schema exclusivo e descartável: o teste nunca toca em tabelas do banco compartilhado
    (TEST_POSTGRES_URL pode apontar para um). Todas as conexões do app e das migrações usam
    o `search_path` deste schema. Um sentinela em `public` precisa sobreviver ao teste."""
    schema = f"t_{uuid.uuid4().hex}"
    sentinela = f"sentinela_{uuid.uuid4().hex}"
    postgres_sql(integration_settings, f"CREATE SCHEMA {schema}")
    postgres_sql(integration_settings, f"CREATE TABLE public.{sentinela} (v int)")
    # Identificadores não vão como parâmetro; os nomes saem de uuid4().hex.
    postgres_sql(integration_settings, f"INSERT INTO public.{sentinela} VALUES (1)")  # noqa: S608
    try:
        yield integration_settings.model_copy(update={"postgres_schema": schema})
        restou = postgres_sql(integration_settings, f"SELECT v FROM public.{sentinela}")  # noqa: S608
        assert restou == [(1,)], "o teste mexeu em dados fora do próprio schema"
    finally:
        postgres_sql(integration_settings, f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        postgres_sql(integration_settings, f"DROP TABLE IF EXISTS public.{sentinela}")


def migrar_com_conta(settings: Settings) -> None:
    """Migra o schema do teste e cria a conta de `liberar_sessao`, dona das conversas dela."""
    from irpf_ai.db import migrate

    migrate.upgrade(settings)
    postgres_sql(
        settings,
        "INSERT INTO usuarios (id, usuario, nome, papel, senha_hash) "
        "VALUES (:id, 'teste', 'Teste', 'admin', 'sem-login')",
        {"id": SESSAO_DE_TESTE.conta_id},
    )


class Pessoa:
    """Uma pessoa logada, com os próprios cookies e CSRF, sobre UM TestClient: cada TestClient
    aberto tem o seu event loop, e os pools da app são de um só."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._cookie: str | None = None
        self.csrf: dict[str, str] = {}

    def entrar(self, usuario: str, senha: str) -> Any:
        self.csrf = {}
        return self.post("/v1/sessao", json={"usuario": usuario, "senha": senha})

    def request(self, metodo: str, url: str, **kwargs: Any) -> Any:
        self._client.cookies.clear()
        cookie = {"cookie": f"irpf_sessao={self._cookie}"} if self._cookie else {}
        resposta = self._client.request(metodo, url, headers={**self.csrf, **cookie}, **kwargs)
        self._cookie = resposta.cookies.get("irpf_sessao") or self._cookie
        if url.startswith("/v1/sessao") and metodo != "GET" and resposta.status_code == 200:
            self.csrf = {"X-CSRF-Token": resposta.json()["csrf_token"]}
        return resposta

    def get(self, url: str, **kwargs: Any) -> Any:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        return self.request("POST", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> Any:
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> Any:
        return self.request("DELETE", url, **kwargs)
