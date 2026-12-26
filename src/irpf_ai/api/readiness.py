"""Checagens do `/ready`: cada dependência responde a um comando trivial, em paralelo.

A resposta leva só o nome da dependência e o resultado (`ok`, `falha`, `timeout`). O tipo
do erro vai para o log, sem mensagem (que pode trazer host ou credencial).
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Literal

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.graph.client import GraphClient

log = get_logger(__name__)

Check = Callable[[], Awaitable[object]]
CheckResult = Literal["ok", "falha", "timeout"]


def dependency_checks(
    graph: GraphClient, redis: Redis, engine: AsyncEngine, *, timeout_s: float
) -> dict[str, Check]:
    async def neo4j() -> None:
        await graph.read("RETURN 1 AS ok", timeout_s=timeout_s)  # sessão de leitura

    async def redis_ping() -> None:
        await redis.ping()

    async def postgres() -> None:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    return {"neo4j": neo4j, "redis": redis_ping, "postgres": postgres}


def agent_check(agent: object, settings: Settings) -> Check:
    """O agente de respostas está montado, e o stub só aparece onde é permitido (local/test).

    As dependências dele (Neo4j e Redis) já têm check próprio; este pega a app de pé sem o
    agente real.
    """

    async def agente() -> None:
        if agent is None:
            msg = "agente de respostas não montado"
            raise RuntimeError(msg)
        if isinstance(agent, StubAnswerAgent) and settings.app_env not in ("local", "test"):
            msg = "stub de respostas fora de local/test"
            raise RuntimeError(msg)

    return agente


async def run_checks(checks: Mapping[str, Check], timeout_s: float) -> dict[str, CheckResult]:
    async def um(nome: str, check: Check) -> tuple[str, CheckResult]:
        try:
            async with asyncio.timeout(timeout_s):
                await check()
        except TimeoutError:
            log.warning("ready_timeout", dependencia=nome, timeout_s=timeout_s)
            return nome, "timeout"
        except Exception as exc:
            log.warning("ready_falha", dependencia=nome, exc_info=exc)
            return nome, "falha"
        return nome, "ok"

    return dict(await asyncio.gather(*(um(nome, check) for nome, check in checks.items())))
