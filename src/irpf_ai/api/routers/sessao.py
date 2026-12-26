"""`/v1/sessao`: login, consulta e logout do usuário único da PoC (#59).

O login devolve o token CSRF no corpo e grava o cookie `irpf_sessao` (httpOnly, Secure,
SameSite=Lax). Toda mutação da API manda esse token no header `X-CSRF-Token`.
"""

import ipaddress
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from irpf_ai.api.deps import get_app_settings
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.api.session import (
    COOKIE_SESSAO,
    RESPOSTAS_MUTACAO,
    RESPOSTAS_SESSAO,
    Sessao,
    SessionStore,
    credenciais_validas,
    exigir_sessao,
    exigir_sessao_com_csrf,
    get_session_store,
)
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger

router = APIRouter(prefix="/v1", tags=["sessão"])
log = get_logger(__name__)


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"usuario": "escritorio", "senha": "********"}]},
    )

    usuario: str = Field(min_length=1, max_length=200)
    senha: str = Field(min_length=1, max_length=500)


class SessaoResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"examples": [{"usuario": "escritorio", "csrf_token": "c2VjcmV0..."}]}
    )

    usuario: str
    csrf_token: str = Field(description="Mandar no header X-CSRF-Token em toda mutação.")


def _ip(request: Request) -> str:
    """IP do cliente para o limite de login (#95).

    Vale o `X-Real-IP`: no domínio público é a borda do Railway que o grava (a documentação
    só garante este header como IP do cliente) e, pela rede privada, o repasse do web, que o
    sobrescreve com o IP que recebeu da borda. Só um endereço IP sozinho é aceito (lista, nome
    ou porta caem fora, assim como o header repetido). O `X-Forwarded-For` nunca é usado: o cliente escreve nele. Sem
    `X-Real-IP` válido (uso local), o peer direto da conexão.
    """
    valores = request.headers.getlist("x-real-ip")
    if len(valores) == 1:  # repetido (várias linhas) é tão suspeito quanto uma lista
        try:
            return ipaddress.ip_address(valores[0].strip()).compressed
        except ValueError:
            pass
    return request.client.host if request.client else "desconhecido"


@router.post(
    "/sessao",
    summary="Entrar (grava o cookie de sessão)",
    responses={
        401: {"model": ErrorResponse, "description": "Usuário ou senha inválidos."},
        429: {
            "model": ErrorResponse,
            "description": "Muitas tentativas de login a partir deste IP.",
            "headers": {
                "Retry-After": {
                    "description": "Segundos até liberar o login.",
                    "schema": {"type": "integer"},
                }
            },
        },
    },
)
async def entrar(
    body: LoginRequest,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    store: Annotated[SessionStore, Depends(get_session_store)],
) -> SessaoResponse:
    ip = _ip(request)
    if (espera := await store.bloqueio_s(ip)) > 0:
        raise ApiError(
            429,
            "muitas_tentativas",
            "Muitas tentativas de login. Tente de novo mais tarde.",
            headers={"Retry-After": str(espera)},
        )
    if not credenciais_validas(settings, body.usuario, body.senha):
        await store.registrar_falha(ip)
        log.warning("login_falhou")  # sem usuário nem senha no log
        raise ApiError(401, "credenciais_invalidas", "Usuário ou senha inválidos.")
    await store.limpar_falhas(ip)
    sessao = await store.criar(body.usuario)
    # Cookie de sessão (sem Max-Age): a validade é do servidor, renovada a cada uso.
    response.set_cookie(
        COOKIE_SESSAO,
        sessao.token,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return SessaoResponse(usuario=sessao.usuario, csrf_token=sessao.csrf_token)


@router.get("/sessao", summary="Sessão atual", responses=RESPOSTAS_SESSAO)
async def sessao_atual(sessao: Annotated[Sessao, Depends(exigir_sessao)]) -> SessaoResponse:
    return SessaoResponse(usuario=sessao.usuario, csrf_token=sessao.csrf_token)


@router.delete(
    "/sessao",
    status_code=204,
    summary="Sair (apaga a sessão e o cookie)",
    responses=RESPOSTAS_MUTACAO,
)
async def sair(
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    response: Response,
) -> None:
    await store.apagar(sessao.token)
    response.delete_cookie(COOKIE_SESSAO, path="/", httponly=True, secure=True, samesite="lax")
