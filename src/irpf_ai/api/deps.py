"""Dependências compartilhadas dos routers (FastAPI `Depends`)."""

from fastapi import Request

from irpf_ai.core.config import Settings
from irpf_ai.graph.client import GraphClient


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_graph(request: Request) -> GraphClient:
    graph: GraphClient = request.app.state.graph
    return graph
