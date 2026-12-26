"""`/v1/sessao`: login, consulta, logout e troca de senha (#59; contas no ADR 0015).

O login devolve o token CSRF no corpo e grava o cookie `irpf_sessao` (httpOnly, Secure,
SameSite=Lax). Toda mutação da API manda esse token no header `X-CSRF-Token`.
"""

import ipaddress
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from irpf_ai.api.deps import get_app_settings
from irpf_ai.api.errors import NAO_IMPLEMENTADO, ApiError, ErrorResponse, nao_implementado
from irpf_ai.api.session import (
    COOKIE_SESSAO,
    RESPOSTAS_MUTACAO,
    RESPOSTAS_SESSAO,
    SENHA_MAXIMA,
    SENHA_MINIMA,
    Papel,
    Sessao,
    SessionStore,
    credenciais_validas,
    exigir_sessao,
    exigir_sessao_com_csrf,
    get_session_store,
    id_da_conta,
    papel_da_sessao,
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
        json_schema_extra={
            "examples": [
                {
                    "id": "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
                    "usuario": "escritorio",
                    "nome": "Escritório",
                    "papel": "admin",
                    "troca_de_senha_obrigatoria": False,
                    "csrf_token": "c2VjcmV0...",
                }
            ]
        }
    )

    id: str = Field(
        description="O id da conta (o mesmo de /v1/admin/usuarios): a gestão de "
        "usuários reconhece a linha da própria pessoa."
    )
    usuario: str = Field(description="O login canônico da conta, em minúsculas.")
    nome: str = Field(description="O nome de exibição (a saudação do web).")
    papel: Papel
    troca_de_senha_obrigatoria: bool = Field(
        description="Verdadeiro: a sessão só serve para ler e encerrar a sessão e trocar a senha; "
        "o resto responde 403 `troca_de_senha_obrigatoria` (ADR 0015)."
    )
    csrf_token: str = Field(description="Mandar no header X-CSRF-Token em toda mutação.")


def _resposta(sessao: Sessao) -> SessaoResponse:
    """Com o usuário único de hoje (ADR 0015): o `usuario` é o login canônico, em minúsculas, como
    o OpenAPI publica; o nome de exibição é o login como configurado; o papel é admin. A
    comparação das credenciais não muda (revisão do Lince no #251)."""
    return SessaoResponse(
        id=id_da_conta(sessao),
        usuario=sessao.usuario.lower(),
        nome=sessao.usuario,
        papel=papel_da_sessao(sessao),
        troca_de_senha_obrigatoria=False,
        csrf_token=sessao.csrf_token,
    )


# O limite rígido da requisição (acima dele, 422 `validation_error`). A política (de
# SENHA_MINIMA a SENHA_MAXIMA) é conferida pela api, com o código da regra, e publicada no schema.
_LIMITE_DA_REQUISICAO = 1024


class TrocaDeSenha(BaseModel):
    model_config = ConfigDict(extra="forbid")

    senha_atual: str = Field(min_length=1, max_length=_LIMITE_DA_REQUISICAO)
    senha_nova: str = Field(
        min_length=1,
        max_length=_LIMITE_DA_REQUISICAO,
        json_schema_extra={"minLength": SENHA_MINIMA, "maxLength": SENHA_MAXIMA},
        description=f"De {SENHA_MINIMA} a {SENHA_MAXIMA} caracteres (code points, contados "
        "DEPOIS do NFKC), com espaço e qualquer Unicode imprimível, sem regra de composição. A "
        "que falha volta 422 com o código da regra: `senha_curta` (também com menos de 8 "
        "caracteres úteis, sem espaços, invisíveis, separadores e acentos), `senha_longa`, "
        "`senha_comum` (lista local de senhas comuns ou vazadas e padrões esperados: palavra "
        "comum com números, teclado, repetição, sequência), `senha_igual_usuario` (igual ou "
        "contida no login ou no nome, ou contendo o login, o nome ou uma parte deles com 6 ou "
        "mais), `senha_igual_temporaria` ou `senha_igual_atual` (também contendo-as). Detalhes "
        "no ADR 0015.",
    )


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
        401: {
            "model": ErrorResponse,
            "description": "credenciais_invalidas; ou senha_temporaria_expirada, só depois que "
            "a temporária confere e está vencida (não revela quais contas existem): peça outra "
            "ao admin. As duas contam no limite de tentativas do IP.",
        },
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
    return _resposta(sessao)


@router.get("/sessao", summary="Sessão atual", responses=RESPOSTAS_SESSAO)
async def sessao_atual(sessao: Annotated[Sessao, Depends(exigir_sessao)]) -> SessaoResponse:
    return _resposta(sessao)


@router.post(
    "/sessao/senha",
    summary="Trocar a própria senha (grava uma sessão nova)",
    responses={
        **RESPOSTAS_SESSAO,
        403: {
            "model": ErrorResponse,
            "description": "senha_atual_incorreta ou X-CSRF-Token ausente ou inválido.",
        },
        422: {
            "model": ErrorResponse,
            "description": "senha_curta, senha_longa, senha_comum, senha_igual_usuario, "
            "senha_igual_temporaria, senha_igual_atual ou validation_error (requisição "
            "inválida, também a senha com caractere de controle, como tab ou quebra de linha, "
            "não atribuído ou surrogate). A senha nunca volta na resposta.",
        },
        429: {
            "model": ErrorResponse,
            "description": "muitas_tentativas: o mesmo limite por IP do login.",
            "headers": {
                "Retry-After": {
                    "description": "Segundos até liberar.",
                    "schema": {"type": "integer"},
                }
            },
        },
        **NAO_IMPLEMENTADO,
    },
)
async def trocar_senha(
    body: TrocaDeSenha, _sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)]
) -> SessaoResponse:
    """Também na troca obrigatória. Todas as sessões da conta, inclusive esta, deixam de valer:
    a resposta grava o cookie novo e traz o CSRF novo (ADR 0015)."""
    del body
    raise nao_implementado(201)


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
