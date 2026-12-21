"""Cliente async do Neo4j: um driver (pool) por processo, leitura e escrita separadas.

- `read`/`write`: consultas com parâmetros (nunca interpolar valores no Cypher) e timeout de
  transação explícito. `read` roteia para leitura: no Aura vai para réplicas, e o servidor
  recusa escrita.
- `read_session`/`write_session`: sessões com modo de acesso fixo, para transações gerenciadas
  (`execute_read`/`execute_write`) e cargas em lote (`UNWIND $linhas`).
"""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, LiteralString, Self

from neo4j import (
    READ_ACCESS,
    WRITE_ACCESS,
    AsyncDriver,
    AsyncGraphDatabase,
    AsyncSession,
    Query,
    Record,
    RoutingControl,
)

from irpf_ai.core.config import Settings


class GraphClient:
    def __init__(self, driver: AsyncDriver, *, database: str, query_timeout_s: float) -> None:
        self._driver = driver
        self.database = database
        self.query_timeout_s = query_timeout_s

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        driver = AsyncGraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_username, settings.neo4j_password.get_secret_value()),
            max_connection_pool_size=settings.neo4j_max_pool_size,
            connection_timeout=settings.neo4j_connection_timeout_s,
            connection_acquisition_timeout=settings.neo4j_acquisition_timeout_s,
            max_transaction_retry_time=settings.neo4j_query_timeout_s,
            # Conexões ociosas são testadas antes do uso (o proxy do Railway derruba ociosas).
            liveness_check_timeout=30.0,
        )
        return cls(
            driver, database=settings.neo4j_database, query_timeout_s=settings.neo4j_query_timeout_s
        )

    @property
    def driver(self) -> AsyncDriver:
        return self._driver

    async def verify(self) -> None:
        """Levanta exceção se o servidor não responder (usado pelo /ready)."""
        await self._driver.verify_connectivity()

    async def close(self) -> None:
        await self._driver.close()

    def _query(self, cypher: LiteralString, timeout_s: float | None) -> Query:
        return Query(cypher, timeout=timeout_s or self.query_timeout_s)

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        records, _, _ = await self._driver.execute_query(
            self._query(cypher, timeout_s),
            dict(params or {}),
            routing_=RoutingControl.READ,
            database_=self.database,
        )
        return list(records)

    async def write(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        records, _, _ = await self._driver.execute_query(
            self._query(cypher, timeout_s),
            dict(params or {}),
            routing_=RoutingControl.WRITE,
            database_=self.database,
        )
        return list(records)

    @asynccontextmanager
    async def read_session(self) -> AsyncIterator[AsyncSession]:
        async with self._driver.session(
            database=self.database, default_access_mode=READ_ACCESS
        ) as session:
            yield session

    @asynccontextmanager
    async def write_session(self) -> AsyncIterator[AsyncSession]:
        async with self._driver.session(
            database=self.database, default_access_mode=WRITE_ACCESS
        ) as session:
            yield session
