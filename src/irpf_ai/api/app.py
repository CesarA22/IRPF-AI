"""Fábrica da aplicação FastAPI.

Rodar: `uvicorn irpf_ai.api.app:create_app --factory`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from irpf_ai import __version__
from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheRespostas
from irpf_ai.agents.contract import AnswerAgent
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.auth import BasicAuthMiddleware
from irpf_ai.api.chat_service import ChatService, ConversationMemory, NoAudit
from irpf_ai.api.errors import install_error_handlers
from irpf_ai.api.middleware import RequestContextMiddleware
from irpf_ai.api.routers import chat, health
from irpf_ai.cache.client import create_redis
from irpf_ai.cache.memory import RedisConversationMemory
from irpf_ai.core.config import Settings, get_settings
from irpf_ai.core.logging import configure_logging, get_logger
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import MigrationContext, apply_migrations
from irpf_ai.playground.app import montar_playground

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    log.info("app_start", env=settings.app_env, version=__version__, commit=settings.git_commit)
    # Pools são criados uma vez e reaproveitados (o driver só conecta no primeiro uso).
    graph = GraphClient.from_settings(settings)
    app.state.graph = graph
    app.state.redis = create_redis(settings)
    app.state.db = create_db_engine(settings)
    # Agente injetado (testes) ou o configurado. A construção não faz I/O nem exige OPENAI_*.
    agente_real: AgenteRespostas | None = None
    agente: AnswerAgent | None = app.state.answer_agent
    if agente is None:
        if settings.answer_agent == "stub":
            agente = StubAnswerAgent()
        else:
            cache = CacheRespostas(app.state.redis, ttl_s=settings.agent_cache_ttl_s)
            agente = agente_real = AgenteRespostas(graph, settings, cache=cache)
    app.state.answer_agent = agente
    log.info("agente_de_respostas", implementacao=type(agente).__name__)
    memory = app.state.chat_memory or RedisConversationMemory(
        app.state.redis, max_turns=settings.chat_memory_turns, ttl_s=settings.chat_memory_ttl_s
    )
    app.state.chat = _chat_service(settings, agente, memory)
    if settings.neo4j_migrate_on_startup:
        await _migrate_best_effort(graph, settings)
    try:
        yield
    finally:
        # Primeiro o chat (auditoria e memória pendentes usam os pools), depois as gravações
        # de cache do agente que montamos aqui (injetado não tem o que esperar), e os pools.
        await app.state.chat.aclose()
        if agente_real is not None:
            await agente_real.aguardar_segundo_plano()
        await graph.close()
        await app.state.redis.aclose()
        await app.state.db.dispose()
        log.info("app_stop")


async def _migrate_best_effort(graph: GraphClient, settings: Settings) -> None:
    # Não derruba a API: o /health segue vivo e o erro fica no log (o CLI é o caminho principal).
    try:
        await apply_migrations(graph, MigrationContext.from_settings(settings))
    except Exception:
        log.exception("migracoes_no_startup_falharam")


def _chat_service(
    settings: Settings, agent: AnswerAgent, memory: ConversationMemory
) -> ChatService:
    chave = settings.pseudonimo_key
    return ChatService(
        agent,
        sanitize=lambda texto: pseudonimizar_texto(texto, chave),
        memory=memory,
        audit=NoAudit(),  # Postgres na parte 4 do #6
        timeout_s=settings.chat_timeout_s,
        agent_deadline_s=settings.agent_deadline_s,
    )


def create_app(
    settings: Settings | None = None,
    *,
    answer_agent: AnswerAgent | None = None,
    chat_memory: ConversationMemory | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(
        level=settings.log_level,
        json_logs=settings.use_json_logs,
        raise_exceptions=settings.app_env == "test",
    )

    app = FastAPI(
        title="IRPF-AI",
        version=__version__,
        description="API da PoC DIRPF (Choaib & Paiva / K&F).",
        lifespan=lifespan,
    )
    app.state.settings = settings
    # None: o lifespan monta o agente de ANSWER_AGENT (real por padrão). Testes injetam.
    app.state.answer_agent = answer_agent
    # Memória em Redis por padrão; testes unitários injetam uma em memória.
    app.state.chat_memory = chat_memory

    install_error_handlers(app)
    if settings.app_user and settings.app_password:
        # Antes do RequestContextMiddleware: este fica por fora e o 401 já sai com request_id.
        app.add_middleware(
            BasicAuthMiddleware,
            usuario=settings.app_user,
            senha=settings.app_password.get_secret_value(),
        )
    else:
        log.warning("acesso_aberto", motivo="APP_USER/APP_PASSWORD ausentes (só local/test)")
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    # Routers de negócio entram sob o prefixo /v1.
    app.include_router(chat.router)
    # Playground (#15): só com PLAYGROUND_USER e PLAYGROUND_PASSWORD, atrás de HTTP Basic.
    montar_playground(app, settings)
    return app
