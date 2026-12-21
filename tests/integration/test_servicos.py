"""Smoke test: os três serviços de integração respondem com as credenciais do `Settings`."""

import asyncpg
import pytest
from neo4j import AsyncGraphDatabase
from redis.asyncio import Redis

from irpf_ai.core.config import Settings

pytestmark = pytest.mark.integration


async def test_neo4j_responde(integration_settings: Settings) -> None:
    auth = (
        integration_settings.neo4j_username,
        integration_settings.neo4j_password.get_secret_value(),
    )
    async with AsyncGraphDatabase.driver(integration_settings.neo4j_uri, auth=auth) as driver:
        await driver.verify_connectivity()
        records, _, _ = await driver.execute_query("RETURN 1 AS n")
    assert records[0]["n"] == 1


async def test_redis_responde(integration_settings: Settings) -> None:
    client = Redis.from_url(integration_settings.redis_url.get_secret_value())
    try:
        assert await client.ping()
    finally:
        await client.aclose()


async def test_postgres_responde(integration_settings: Settings) -> None:
    dsn = integration_settings.database_url_async.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        assert await conn.fetchval("SELECT 1") == 1
    finally:
        await conn.close()
