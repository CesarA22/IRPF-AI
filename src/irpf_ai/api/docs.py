"""OpenAPI e documentação interativa, atrás da sessão (#59).

- `/openapi.json`, `/docs` e `/redoc` exigem sessão em todos os ambientes: o schema descreve
  a API inteira e não é público.
- O FastAPI lista cada esquema de segurança de uma operação como alternativa (OU). Aqui
  cookie de sessão e X-CSRF-Token são exigidos juntos, então os requisitos de cada operação
  viram um objeto só (E).
- Os links da documentação são relativos, para funcionar atrás do proxy do Next.js (/api/...).
"""

from typing import Annotated, Any

from fastapi import Depends, FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse

from irpf_ai.api.session import Sessao, exigir_sessao


def gerar_openapi(app: FastAPI) -> dict[str, Any]:
    if app.openapi_schema is not None:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title, version=app.version, description=app.description, routes=app.routes
    )
    for caminho in schema.get("paths", {}).values():
        for operacao in caminho.values():
            requisitos = operacao.get("security")
            if isinstance(requisitos, list) and len(requisitos) > 1:
                operacao["security"] = [{k: v for req in requisitos for k, v in req.items()}]
    app.openapi_schema = schema
    return schema


def instalar_documentacao(app: FastAPI) -> None:
    """Liga as rotas de documentação protegidas. A app deve ser criada sem as padrão."""
    app.openapi = lambda: gerar_openapi(app)  # type: ignore[method-assign]

    @app.get("/openapi.json", include_in_schema=False)
    async def openapi(_: Annotated[Sessao, Depends(exigir_sessao)]) -> JSONResponse:
        return JSONResponse(app.openapi())

    @app.get("/docs", include_in_schema=False)
    async def docs(_: Annotated[Sessao, Depends(exigir_sessao)]) -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="./openapi.json", title=f"{app.title} - docs")

    @app.get("/redoc", include_in_schema=False)
    async def redoc(_: Annotated[Sessao, Depends(exigir_sessao)]) -> HTMLResponse:
        return get_redoc_html(openapi_url="./openapi.json", title=f"{app.title} - redoc")
