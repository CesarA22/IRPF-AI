"""Dependências compartilhadas dos routers (FastAPI `Depends`)."""

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.api.chat_service import ChatService
from irpf_ai.api.readiness import Check, agent_check, dependency_checks
from irpf_ai.core.config import Settings
from irpf_ai.db.contas import ContaStore
from irpf_ai.graph.client import GraphClient


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_graph(request: Request) -> GraphClient:
    graph: GraphClient = request.app.state.graph
    return graph


def get_ready_checks(request: Request) -> dict[str, Check]:
    state = request.app.state
    settings: Settings = state.settings
    checks = dependency_checks(
        state.graph, state.redis, state.db, timeout_s=settings.ready_timeout_s
    )
    checks["agente"] = agent_check(state.answer_agent, settings)
    return checks


def get_chat_service(request: Request) -> ChatService:
    service: ChatService = request.app.state.chat
    return service


def get_contas(request: Request) -> ContaStore:
    contas: ContaStore = request.app.state.contas
    return contas


def get_db(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.db
    return engine
