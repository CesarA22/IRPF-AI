"""Fábrica da aplicação FastAPI.

Rodar: `uvicorn irpf_ai.api.app:create_app --factory`.
"""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from irpf_ai import __version__
from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheExplicacao
from irpf_ai.agents.contract import AnswerAgent
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.agents.titulo import TituladorAgente
from irpf_ai.api.bootstrap import bootstrap_admin
from irpf_ai.api.chat_service import (
    ChatAudit,
    ChatService,
    ConversaStore,
    ConversationMemory,
    Titulador,
)
from irpf_ai.api.docs import instalar_documentacao
from irpf_ai.api.errors import install_error_handlers
from irpf_ai.api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from irpf_ai.api.routers import (
    chat,
    classificacao,
    compartilhados,
    contas,
    conversas,
    documents,
    estatisticas,
    health,
    orquestrador,
    sessao,
    verificador,
)
from irpf_ai.api.routers.chat import CONVERSATION_HEADER
from irpf_ai.api.session import CSRF_HEADER, RedisSessionStore
from irpf_ai.cache.client import create_redis
from irpf_ai.cache.memory import RedisConversationMemory
from irpf_ai.core.config import Settings, get_settings
from irpf_ai.core.logging import configure_logging, get_logger
from irpf_ai.core.security import pseudonimizar_normalizando, pseudonimizar_preservando
from irpf_ai.core.senha import aquecer_async
from irpf_ai.db.audit import PostgresChatAudit
from irpf_ai.db.contas import ContaStore, PostgresContas
from irpf_ai.db.conversas import PostgresConversas
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.migrations import MigrationContext, apply_migrations
from irpf_ai.llm import OpenAIGateway, RedisLLMCache
from irpf_ai.llm.disjuntor import disjuntor_do_provedor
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
    app.state.sessions = RedisSessionStore(
        app.state.redis,
        ttl_s=settings.session_ttl_s,
        max_falhas=settings.login_max_falhas,
        janela_s=settings.login_janela_s,
    )
    app.state.db = create_db_engine(settings)
    app.state.contas = app.state.contas or PostgresContas(app.state.db)
    # Agente injetado (testes) ou o configurado. A construção não faz I/O nem exige OPENAI_*.
    # Um disjuntor do provedor para a explicação e o título (#100): cota esgotada vista por um
    # vale para o outro.
    disjuntor = disjuntor_do_provedor(settings, time.monotonic)
    app.state.disjuntor_llm = disjuntor
    agente_real: AgenteRespostas | None = None
    gateway = _gateway_do_agente(settings, app.state.redis)
    agente: AnswerAgent | None = app.state.answer_agent
    if agente is None:
        if settings.answer_agent == "stub":
            agente = StubAnswerAgent()
        else:
            cache = CacheExplicacao(app.state.redis, ttl_s=settings.agent_cache_ttl_s)
            agente = agente_real = AgenteRespostas(
                graph, settings, cache=cache, gateway=gateway, disjuntor=disjuntor
            )
    app.state.answer_agent = agente
    log.info("agente_de_respostas", implementacao=type(agente).__name__)
    memory = app.state.chat_memory or RedisConversationMemory(
        app.state.redis, max_turns=settings.chat_memory_turns, ttl_s=settings.chat_memory_ttl_s
    )
    chave = settings.pseudonimo_key
    # A conversa e a auditoria gravam o texto como veio, só com o CPF trocado: "1º", "nº" e
    # "§ 1º" relidos iguais aos da resposta ao vivo (#253).
    audit = app.state.chat_audit or PostgresChatAudit(
        app.state.db, sanitize=lambda texto: pseudonimizar_preservando(texto, chave)
    )
    conversas = app.state.chat_conversas or PostgresConversas(
        app.state.db,
        sanitize=lambda texto: pseudonimizar_preservando(texto, chave),
        # Um turno pendente além do teto total (servidor caiu no meio) pode ser retomado.
        pendente_vence_s=settings.chat_timeout_s + 5,
    )
    # Título da conversa (#60): regra sempre; LLM só com a OpenAI configurada (sem I/O aqui).
    # Titulador injetado (testes, evals offline): nenhum gateway é montado.
    gateway_titulo: OpenAIGateway | None = None
    titulador: Titulador | None = app.state.chat_titulador
    if titulador is None:
        gateway_titulo = _gateway_do_titulo(settings, app.state.redis)
        titulador = TituladorAgente(gateway_titulo, disjuntor=disjuntor)
    app.state.chat = _chat_service(settings, agente, memory, audit, conversas, titulador)
    if settings.neo4j_migrate_on_startup:
        await _migrate_best_effort(graph, settings)
    await aquecer_async()  # o hash fictício da conta inexistente, para o primeiro login
    await bootstrap_admin(app.state.contas, settings)
    try:
        yield
    finally:
        # Primeiro o chat (auditoria e memória pendentes usam os pools), depois as gravações
        # de cache do agente que montamos aqui (injetado não tem o que esperar), e os pools.
        await app.state.chat.aclose()
        if gateway_titulo is not None:
            await gateway_titulo.aclose()
        if agente_real is not None:
            await agente_real.aguardar_segundo_plano()
        if gateway is not None:
            await gateway.aclose()  # fecha o cliente da OpenAI; o Redis é compartilhado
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


def _gateway_do_titulo(settings: Settings, redis: Any) -> OpenAIGateway | None:
    """Gateway do título (#60), independente da explicação. Sem ele, o título fica na regra."""
    if settings.titulo_llm == "off":
        return None
    if settings.openai_api_key is None or not settings.openai_model_fast:
        return None
    # RedisLLMCache sem owns_client: o cliente Redis é o da app e fecha no lifespan.
    return OpenAIGateway(settings, cache=RedisLLMCache(redis))


def _gateway_do_agente(settings: Settings, redis: Any) -> OpenAIGateway | None:
    """Gateway da explicação gerada (#14) e da rota vetorial (#200), só com a OpenAI configurada.
    Sem I/O aqui."""
    usa_llm = "on" in (settings.explicacao_llm, settings.rota_vetorial)
    if not usa_llm or settings.answer_agent != "real":
        return None
    if settings.openai_api_key is None or not settings.openai_model_fast:
        log.info("agente_sem_llm", motivo="OPENAI_API_KEY/OPENAI_MODEL_FAST ausentes")
        return None
    # RedisLLMCache sem owns_client: o cliente Redis é o da app e fecha no lifespan.
    return OpenAIGateway(settings, cache=RedisLLMCache(redis))


def _chat_service(
    settings: Settings,
    agent: AnswerAgent,
    memory: ConversationMemory,
    audit: ChatAudit,
    conversas: ConversaStore,
    titulador: Titulador,
) -> ChatService:
    chave = settings.pseudonimo_key
    # O agente, a memória e o titulador recebem a forma normalizada, byte a byte a de antes
    # quando a passada flexível do CPF não acha nada (#254); a conversa, a auditoria e o título
    # emitido, a forma como veio, só com o CPF trocado (#265).
    return ChatService(
        agent,
        sanitize=lambda texto: pseudonimizar_normalizando(texto, chave),
        sanitize_gravacao=lambda texto: pseudonimizar_preservando(texto, chave),
        memory=memory,
        audit=audit,
        timeout_s=settings.chat_timeout_s,
        agent_deadline_s=settings.agent_deadline_s,
        conversas=conversas,
        titulador=titulador,
    )


def create_app(
    settings: Settings | None = None,
    *,
    answer_agent: AnswerAgent | None = None,
    chat_memory: ConversationMemory | None = None,
    chat_audit: ChatAudit | None = None,
    chat_conversas: ConversaStore | None = None,
    chat_titulador: Titulador | None = None,
    conta_store: ContaStore | None = None,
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
        # A documentação padrão é pública; a nossa exige sessão (api/docs.py).
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    # None: o lifespan monta o agente de ANSWER_AGENT (real por padrão). Testes injetam.
    app.state.answer_agent = answer_agent
    # Memória em Redis e auditoria em Postgres por padrão; testes unitários injetam falsas.
    app.state.chat_memory = chat_memory
    app.state.chat_audit = chat_audit
    app.state.chat_conversas = chat_conversas
    app.state.chat_titulador = chat_titulador
    app.state.contas = conta_store

    install_error_handlers(app)
    if settings.cors_origins:
        # Defesa extra: o web chega pelo proxy do Next.js (mesmo site); CORS só para as
        # origens do serviço web deste ambiente, com cookie.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", CSRF_HEADER, REQUEST_ID_HEADER],
            expose_headers=[CONVERSATION_HEADER, REQUEST_ID_HEADER],
        )
    app.add_middleware(RequestContextMiddleware)

    instalar_documentacao(app)
    app.include_router(health.router)
    # Routers de negócio entram sob o prefixo /v1.
    app.include_router(sessao.router)
    # Contas e estatísticas do admin: contrato do ADR 0015 (#201, #202).
    app.include_router(contas.router)
    app.include_router(estatisticas.router)
    app.include_router(chat.router)
    app.include_router(conversas.router)
    # A única rota /v1 sem autenticação: o link público somente leitura.
    app.include_router(compartilhados.router)
    # Token de serviço do n8n (INGEST_TOKEN), não a sessão do usuário (#5).
    app.include_router(documents.router)
    # Confirmação e correção da classificação pelo consultor (#92).
    app.include_router(classificacao.router)
    # Verificador: rodar, listar apontamentos, decisão do consultor e precisão (#132).
    app.include_router(verificador.router)
    # Checklist, orquestração, relatório e minuta do dossiê (#169).
    app.include_router(orquestrador.router)
    # Playground (#15): só com PLAYGROUND_USER e PLAYGROUND_PASSWORD, atrás de HTTP Basic.
    montar_playground(app, settings)
    return app
