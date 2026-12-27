"""`/v1/sessao`: login, consulta, logout e troca de senha (#59; contas no ADR 0015).

O login devolve o token CSRF no corpo e grava o cookie `irpf_sessao` (httpOnly, Secure,
SameSite=Lax). Toda mutação da API manda esse token no header `X-CSRF-Token`.
"""

import ipaddress
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from irpf_ai.api.deps import get_contas
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.api.session import (
    COOKIE_SESSAO,
    SENHA_MAXIMA,
    SENHA_MINIMA,
    ErroDeSenha,
    Papel,
    Sessao,
    SessionStore,
    exigir_sessao,
    exigir_sessao_com_csrf,
    get_session_store,
)
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import login_canonico
from irpf_ai.core.senha import (
    SenhaMalformadaError,
    SenhaRecusadaError,
    conferir_hash_async,
    conferir_politica,
    conferir_sem_conta_async,
    gerar_hash_async,
    precisa_novo_hash,
)
from irpf_ai.db.contas import ContaStore

router = APIRouter(prefix="/v1", tags=["sessão"])
log = get_logger(__name__)

# O limite rígido da requisição (acima dele, 422 `validation_error`), igual no login e na troca:
# uma senha aceita na troca cabe no login. A política (de SENHA_MINIMA a SENHA_MAXIMA) é conferida
# pela api, com o código da regra, e publicada no schema.
_LIMITE_DA_REQUISICAO = 1024


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"usuario": "escritorio", "senha": "********"}]},
    )

    usuario: str = Field(min_length=1, max_length=200)
    senha: str = Field(min_length=1, max_length=_LIMITE_DA_REQUISICAO)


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
    return SessaoResponse(
        id=sessao.conta_id,
        usuario=sessao.usuario,
        nome=sessao.nome,
        papel=sessao.papel,
        troca_de_senha_obrigatoria=sessao.troca_de_senha_obrigatoria,
        csrf_token=sessao.csrf_token,
    )


def _gravar_cookie(response: Response, sessao: Sessao) -> None:
    """Cookie de sessão (sem Max-Age): a validade é do servidor, renovada a cada uso."""
    response.set_cookie(
        COOKIE_SESSAO, sessao.token, path="/", httponly=True, secure=True, samesite="lax"
    )


async def _conferir_limite(store: SessionStore, ip: str) -> None:
    if (espera := await store.bloqueio_s(ip)) > 0:
        raise ApiError(
            429,
            "muitas_tentativas",
            "Muitas tentativas. Tente de novo mais tarde.",
            headers={"Retry-After": str(espera)},
        )


# Sem ecoar a senha.
_MENSAGENS_DA_SENHA: dict[ErroDeSenha, str] = {
    "senha_curta": f"A senha precisa ter pelo menos {SENHA_MINIMA} caracteres.",
    "senha_longa": f"A senha pode ter no máximo {SENHA_MAXIMA} caracteres.",
    "senha_comum": "Esta senha é comum ou fácil de adivinhar. Escolha outra.",
    "senha_igual_usuario": "A senha não pode conter o seu usuário nem o seu nome.",
    "senha_igual_temporaria": "A senha nova não pode repetir a temporária.",
    "senha_igual_atual": "A senha nova não pode repetir a atual.",
}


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
    store: Annotated[SessionStore, Depends(get_session_store)],
    contas: Annotated[ContaStore, Depends(get_contas)],
) -> SessaoResponse:
    ip = _ip(request)
    await _conferir_limite(store, ip)
    # Fora do formato, a conta não existe: nem chega ao banco.
    login = login_canonico(body.usuario)
    conta = await contas.por_login(login) if login is not None else None
    # O argon2 roda sempre (também sem conta e na inativa): o tempo não diz quais contas existem.
    if conta is None:
        confere = await conferir_sem_conta_async(body.senha)
    else:
        confere = await conferir_hash_async(conta.senha_hash, body.senha)
    if conta is None or not confere or not conta.ativa or conta.temporaria_vencida:
        await store.registrar_falha(ip)
        log.warning("login_falhou")  # sem usuário nem senha no log
        await contas.auditar(
            "login_falhou", ator_id=None, alvo_id=conta.id if conta is not None else None
        )
        if conta is not None and confere and conta.ativa:
            raise ApiError(
                401, "senha_temporaria_expirada", "A senha temporária venceu. Peça outra ao admin."
            )
        raise ApiError(401, "credenciais_invalidas", "Usuário ou senha inválidos.")
    await store.limpar_falhas(ip)
    novo_hash = await gerar_hash_async(body.senha) if precisa_novo_hash(conta.senha_hash) else None
    await contas.registrar_login(conta, novo_hash=novo_hash)
    sessao = await store.criar(conta)
    _gravar_cookie(response, sessao)
    return _resposta(sessao)


_SEM_SESSAO: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Sem sessão válida."}
}


@router.get("/sessao", summary="Sessão atual", responses=_SEM_SESSAO)
async def sessao_atual(sessao: Annotated[Sessao, Depends(exigir_sessao)]) -> SessaoResponse:
    return _resposta(sessao)


@router.post(
    "/sessao/senha",
    summary="Trocar a própria senha (grava uma sessão nova)",
    responses={
        **_SEM_SESSAO,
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
    },
)
async def trocar_senha(
    body: TrocaDeSenha,
    request: Request,
    response: Response,
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    contas: Annotated[ContaStore, Depends(get_contas)],
) -> SessaoResponse:
    """Também na troca obrigatória. Todas as sessões da conta, inclusive esta, deixam de valer:
    a resposta grava o cookie novo e traz o CSRF novo (ADR 0015)."""
    ip = _ip(request)
    await _conferir_limite(store, ip)
    sem_sessao = ApiError(401, "sessao_necessaria", "Sessão necessária.")
    conta = await contas.por_id(sessao.conta_id)
    if (
        conta is None
        or not conta.ativa
        or conta.versao_sessao != sessao.versao  # mudou depois de a sessão ser conferida
        or conta.temporaria_vencida  # o login seguinte diz para pedir outra
    ):
        await store.apagar(sessao.token)
        raise sem_sessao
    if not await conferir_hash_async(conta.senha_hash, body.senha_atual):
        await store.registrar_falha(ip)
        raise ApiError(403, "senha_atual_incorreta", "A senha atual não confere.")
    pendente = conta.troca_de_senha_obrigatoria
    try:
        conferir_politica(
            body.senha_nova,
            usuario=conta.usuario,
            nome=conta.nome,
            temporaria=body.senha_atual if pendente else None,
            atual=None if pendente else body.senha_atual,
        )
    except SenhaRecusadaError as erro:
        raise ApiError(422, erro.codigo, _MENSAGENS_DA_SENHA[erro.codigo]) from None
    except SenhaMalformadaError:
        raise ApiError(422, "validation_error", "Requisição inválida.") from None
    nova = await contas.trocar_senha(conta, novo_hash=await gerar_hash_async(body.senha_nova))
    await store.apagar(sessao.token)
    if nova is None:  # a conta mudou, ou a temporária venceu, durante o argon2
        raise sem_sessao
    await store.limpar_falhas(ip)
    sessao_nova = await store.criar(nova)
    _gravar_cookie(response, sessao_nova)
    return _resposta(sessao_nova)


@router.delete(
    "/sessao",
    status_code=204,
    summary="Sair (apaga a sessão e o cookie)",
    responses={
        **_SEM_SESSAO,
        403: {"model": ErrorResponse, "description": "X-CSRF-Token ausente ou inválido."},
    },
)
async def sair(
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    store: Annotated[SessionStore, Depends(get_session_store)],
    contas: Annotated[ContaStore, Depends(get_contas)],
    response: Response,
) -> None:
    await store.apagar(sessao.token)
    try:
        await contas.auditar("logout", ator_id=sessao.conta_id, alvo_id=sessao.conta_id)
    except Exception:  # a sessão já foi encerrada: a auditoria não impede a saída
        log.exception("auditoria_do_logout_falhou")
    response.delete_cookie(COOKIE_SESSAO, path="/", httponly=True, secure=True, samesite="lax")
