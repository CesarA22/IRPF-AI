"""Nenhuma rota /v1 fica sem sessão, e a documentação não é pública (#59)."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.routers.documents import exigir_token_ingestao
from irpf_ai.api.session import exigir_sessao, exigir_sessao_com_csrf
from irpf_ai.core.config import Settings

# Rotas /v1 abertas de propósito, por (método, caminho): o login e o link compartilhado
# público (#59, parte 3). Nada mais.
V1_ABERTAS = {("POST", "/v1/sessao"), ("GET", "/v1/compartilhados/{token}")}
# Rotas /v1 de serviço: autenticadas pelo token do n8n (INGEST_TOKEN), não pela sessão.
V1_SERVICO = {("POST", "/v1/documents")}
SEGUROS = {"GET", "HEAD", "OPTIONS"}


def _chamadas(dependant: Dependant) -> set[Callable[..., Any]]:
    encontradas: set[Callable[..., Any]] = set()
    for dep in dependant.dependencies:
        if dep.call is not None:
            encontradas.add(dep.call)
        encontradas |= _chamadas(dep)
    return encontradas


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit())


def _rotas(app: FastAPI) -> list[tuple[str, set[str], set[Callable[..., Any]]]]:
    """(caminho efetivo, métodos, dependências) de cada rota, com prefixo e dependências do
    router incluídos (nesta versão do FastAPI, `app.routes` não achata os routers)."""
    rotas = []
    for contexto in iter_route_contexts(app.routes):
        rota = contexto.route
        if isinstance(rota, APIRoute):
            rotas.append((contexto.path, set(contexto.methods or ()), _chamadas(rota.dependant)))
    return rotas


def test_toda_rota_v1_exige_sessao_e_mutacao_exige_csrf(app: FastAPI) -> None:
    rotas_v1 = [r for r in _rotas(app) if r[0].startswith("/v1")]
    assert len(rotas_v1) >= 3, "rotas /v1 não encontradas: o teste não protegeria nada"
    problemas: list[str] = []
    for caminho, metodos, chamadas in rotas_v1:
        for metodo in metodos:
            if (metodo, caminho) in V1_ABERTAS:
                continue
            if (metodo, caminho) in V1_SERVICO:
                if exigir_token_ingestao not in chamadas:
                    problemas.append(f"{metodo} {caminho} sem token de serviço")
                continue
            if exigir_sessao not in chamadas:
                problemas.append(f"{metodo} {caminho} sem sessão")
            if metodo not in SEGUROS and exigir_sessao_com_csrf not in chamadas:
                problemas.append(f"{metodo} {caminho} sem CSRF")
    assert problemas == []


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize("caminho", ["/openapi.json", "/docs", "/redoc"])
def test_documentacao_exige_sessao(client: TestClient, caminho: str) -> None:
    response = client.get(caminho)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "sessao_necessaria"


def test_health_e_ready_continuam_abertos(app: FastAPI) -> None:
    abertas = {caminho: chamadas for caminho, _, chamadas in _rotas(app)}
    assert {"/health", "/ready"} <= set(abertas)
    for caminho in ("/health", "/ready"):
        assert exigir_sessao not in abertas[caminho]


def test_documentacao_esta_atras_da_sessao(app: FastAPI) -> None:
    rotas = {caminho: chamadas for caminho, _, chamadas in _rotas(app)}
    for caminho in ("/openapi.json", "/docs", "/redoc"):
        assert exigir_sessao in rotas[caminho], caminho


def test_openapi_declara_cookie_csrf_e_erros(app: FastAPI) -> None:
    schema = app.openapi()

    esquemas = schema["components"]["securitySchemes"]
    assert esquemas["sessao"] == {
        "type": "apiKey",
        "in": "cookie",
        "name": "irpf_sessao",
        "description": esquemas["sessao"]["description"],
    }
    assert (esquemas["csrf"]["in"], esquemas["csrf"]["name"]) == ("header", "X-CSRF-Token")

    chat = schema["paths"]["/v1/chat"]["post"]
    assert chat["security"] == [{"sessao": [], "csrf": []}]  # os dois juntos, não um ou outro
    assert {"401", "403"} <= set(chat["responses"])

    sessao = schema["paths"]["/v1/sessao"]
    assert sessao["get"]["security"] == [{"sessao": []}]
    assert sessao["delete"]["security"] == [{"sessao": [], "csrf": []}]
    assert "security" not in sessao["post"]  # o login é aberto
    retry = sessao["post"]["responses"]["429"]["headers"]["Retry-After"]
    assert retry["schema"] == {"type": "integer"}


def test_exemplos_do_openapi_valem_contra_os_proprios_schemas(app: FastAPI) -> None:
    """O Vitral gera os tipos e o MSW do OpenAPI (#59): todo exemplo precisa ser válido."""
    from pydantic import BaseModel

    from irpf_ai.api.routers import chat, compartilhados, contas, conversas, sessao

    modelos: list[type[BaseModel]] = [
        chat.ChatRequest,
        contas.Conta,
        contas.ContaCriada,
        contas.SenhaTemporaria,
        conversas.ListaConversas,
        conversas.ConversaDetalhe,
        conversas.Exclusao,
        conversas.LinkCompartilhado,
        conversas.AtualizarConversa,
        compartilhados.Compartilhado,
        sessao.LoginRequest,
        sessao.SessaoResponse,
    ]
    # O que é servido em /openapi.json (o FastAPI tira os nulos), não o model_json_schema().
    servidos = app.openapi()["components"]["schemas"]
    for modelo in modelos:
        exemplos = servidos[modelo.__name__].get("examples", [])
        assert exemplos, f"{modelo.__name__} sem exemplo"
        for exemplo in exemplos:
            modelo.model_validate(exemplo)
