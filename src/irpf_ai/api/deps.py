"""Dependências compartilhadas dos routers (FastAPI `Depends`)."""

from fastapi import Request

from irpf_ai.core.config import Settings


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings
