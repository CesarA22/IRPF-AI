"""Sessão das contas (#59, #201; ADR 0015): cookie httpOnly, CSRF e limite de tentativas.

- O token da sessão é aleatório (256 bits) e só vai no cookie. No Redis fica o SHA-256 dele:
  quem lê o Redis não consegue montar um cookie válido.
- A expiração é deslizante (`GETEX`): cada requisição renova `SESSION_TTL_S`. O cookie é de
  sessão (sem Max-Age): quem controla a validade é o servidor, então quem segue ativo nunca
  perde o cookie antes da hora.
- Toda mutação (POST, PUT, PATCH, DELETE) exige o header `X-CSRF-Token` igual ao token CSRF
  da sessão, comparado em tempo constante.
- Falhas de login contam por IP numa janela; passou do limite, 429 com `Retry-After`.
- A sessão guarda a conta e a versão de sessão dela. A cada requisição, a conta é lida do
  Postgres pela chave primária: desativada, ou com outra versão (troca ou redefinição de senha,
  mudança de papel), a sessão deixa de valer.
- Com a troca de senha obrigatória pendente, a sessão só lê, encerra e troca a senha.
"""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyCookie, APIKeyHeader
from pydantic import BaseModel, StrictInt, StrictStr, ValidationError
from redis.asyncio import Redis

from irpf_ai.api.deps import get_contas
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.core.senha import SENHA_MAXIMA as SENHA_MAXIMA
from irpf_ai.core.senha import SENHA_MINIMA as SENHA_MINIMA
from irpf_ai.core.senha import TEMPORARIA_MINIMA as TEMPORARIA_MINIMA
from irpf_ai.core.senha import TEMPORARIA_VALIDADE_H as TEMPORARIA_VALIDADE_H
from irpf_ai.core.senha import ErroDeSenha as ErroDeSenha
from irpf_ai.db.contas import Conta, ContaStore

# Os papéis das contas (ADR 0015): o admin faz o que o usuário faz e gerencia as contas.
from irpf_ai.db.models import Papel as Papel

# A política de senha (ADR 0015) mora em `core/senha.py`; as constantes que o contrato publica
# são reexportadas daqui (a senha temporária é do sistema e vale até a troca ou até expirar).

COOKIE_SESSAO = "irpf_sessao"
CSRF_HEADER = "X-CSRF-Token"
METODOS_SEGUROS = frozenset({"GET", "HEAD", "OPTIONS"})
_PREFIXO_SESSAO = "sessao:"
_PREFIXO_FALHAS = "login:falhas:"
# O que a sessão pode fazer com a troca de senha obrigatória pendente (ADR 0015).
_LIVRES_NA_TROCA = frozenset(
    {("GET", "/v1/sessao"), ("DELETE", "/v1/sessao"), ("POST", "/v1/sessao/senha")}
)


@dataclass(frozen=True, slots=True)
class Sessao:
    usuario: str  # o login canônico (também o autor gravado no grafo)
    csrf_token: str
    token: str  # o valor do cookie (para encerrar a sessão)
    conta_id: str
    nome: str
    papel: Papel
    troca_de_senha_obrigatoria: bool = False
    versao: int = 0  # a versão da conta conferida nesta requisição


class _Gravada(BaseModel):
    """O que fica no Redis. O nome, o papel e a troca são lidos da conta a cada requisição."""

    conta_id: StrictStr
    csrf: StrictStr
    versao: StrictInt


def _sessao(conta: Conta, *, csrf: str, token: str) -> Sessao:
    return Sessao(
        usuario=conta.usuario,
        csrf_token=csrf,
        token=token,
        conta_id=conta.id,
        nome=conta.nome,
        papel=conta.papel,
        troca_de_senha_obrigatoria=conta.troca_de_senha_obrigatoria,
        versao=conta.versao_sessao,
    )


@dataclass(frozen=True, slots=True)
class SessaoGravada:
    conta_id: str
    csrf_token: str
    versao: int


class SessionStore(Protocol):
    async def criar(self, conta: Conta) -> Sessao: ...

    async def obter(self, token: str) -> SessaoGravada | None: ...

    async def apagar(self, token: str) -> None: ...

    async def bloqueio_s(self, chave: str) -> int:
        """Segundos até liberar o login (0 = liberado)."""
        ...

    async def registrar_falha(self, chave: str) -> None: ...

    async def limpar_falhas(self, chave: str) -> None: ...


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class RedisSessionStore:
    def __init__(self, redis: Redis, *, ttl_s: int, max_falhas: int, janela_s: int) -> None:
        self._redis = redis
        self._ttl_s = ttl_s
        self._max_falhas = max_falhas
        self._janela_s = janela_s

    async def criar(self, conta: Conta) -> Sessao:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        dados = json.dumps({"conta_id": conta.id, "csrf": csrf, "versao": conta.versao_sessao})
        await self._redis.set(_PREFIXO_SESSAO + _hash(token), dados, ex=self._ttl_s)
        return _sessao(conta, csrf=csrf, token=token)

    async def obter(self, token: str) -> SessaoGravada | None:
        bruto = await self._redis.getex(_PREFIXO_SESSAO + _hash(token), ex=self._ttl_s)
        if bruto is None:
            return None
        try:
            gravada = _Gravada.model_validate_json(bruto)
        except ValidationError:
            return None  # sessão de antes das contas: entra de novo
        return SessaoGravada(gravada.conta_id, gravada.csrf, gravada.versao)

    async def apagar(self, token: str) -> None:
        await self._redis.delete(_PREFIXO_SESSAO + _hash(token))

    async def bloqueio_s(self, chave: str) -> int:
        chave_redis = _PREFIXO_FALHAS + chave
        falhas = await self._redis.get(chave_redis)
        if falhas is None or int(falhas) < self._max_falhas:
            return 0
        return max(int(await self._redis.ttl(chave_redis)), 1)

    async def registrar_falha(self, chave: str) -> None:
        chave_redis = _PREFIXO_FALHAS + chave
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(chave_redis)
            pipe.expire(chave_redis, self._janela_s, nx=True)  # a janela conta da 1ª falha
            await pipe.execute()

    async def limpar_falhas(self, chave: str) -> None:
        await self._redis.delete(_PREFIXO_FALHAS + chave)


def get_session_store(request: Request) -> SessionStore:
    store: SessionStore = request.app.state.sessions
    return store


# Esquemas declarados no OpenAPI (o Vitral gera os tipos a partir dele). auto_error=False:
# o 401/403 padronizado sai daqui, não do FastAPI.
ESQUEMA_COOKIE = APIKeyCookie(
    name=COOKIE_SESSAO,
    scheme_name="sessao",
    description="Cookie httpOnly gravado por POST /v1/sessao.",
    auto_error=False,
)
ESQUEMA_CSRF = APIKeyHeader(
    name=CSRF_HEADER,
    scheme_name="csrf",
    description="csrf_token devolvido pelo login; obrigatório em toda mutação.",
    auto_error=False,
)
RESPOSTAS_SESSAO: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Sem sessão válida."},
    403: {
        "model": ErrorResponse,
        "description": "troca_de_senha_obrigatoria: a sessão só lê, encerra e troca a senha.",
    },
}
RESPOSTAS_MUTACAO: dict[int | str, dict[str, Any]] = {
    **RESPOSTAS_SESSAO,
    403: {
        "model": ErrorResponse,
        "description": "csrf_invalido (X-CSRF-Token ausente ou inválido) ou "
        "troca_de_senha_obrigatoria.",
    },
}
REQUISICAO_INVALIDA: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "validation_error: requisição inválida."}
}
RESPOSTAS_ADMIN: dict[int | str, dict[str, Any]] = {
    **RESPOSTAS_SESSAO,
    403: {
        "model": ErrorResponse,
        "description": "papel_insuficiente (só admin), troca_de_senha_obrigatoria ou, numa "
        "mutação, csrf_invalido.",
    },
}


def _conferir_csrf(enviado: str, sessao: Sessao) -> None:
    if not hmac.compare_digest(enviado.encode(), sessao.csrf_token.encode()):
        raise ApiError(403, "csrf_invalido", "Token CSRF ausente ou inválido.")


async def exigir_sessao(
    request: Request,
    store: Annotated[SessionStore, Depends(get_session_store)],
    contas: Annotated[ContaStore, Depends(get_contas)],
    token: Annotated[str | None, Security(ESQUEMA_COOKIE)] = None,
) -> Sessao:
    """Sessão válida (401 sem ela), de conta ativa e na versão atual. Numa mutação, confere
    também o CSRF (403), mesmo que a rota tenha usado esta dependência por engano no lugar de
    `exigir_sessao_com_csrf`. Com a troca de senha pendente, só as rotas dela passam (403)."""
    gravada = await store.obter(token) if token else None
    if token is None or gravada is None:
        raise ApiError(401, "sessao_necessaria", "Sessão necessária.")
    conta = await contas.por_id(gravada.conta_id)
    if conta is None or not conta.ativa or conta.versao_sessao != gravada.versao:
        await store.apagar(token)
        raise ApiError(401, "sessao_necessaria", "Sessão necessária.")
    sessao = _sessao(conta, csrf=gravada.csrf_token, token=token)
    if request.method not in METODOS_SEGUROS:
        _conferir_csrf(request.headers.get(CSRF_HEADER, ""), sessao)
    rota = (request.method, request.scope["path"])
    if sessao.troca_de_senha_obrigatoria and rota not in _LIVRES_NA_TROCA:
        raise ApiError(
            403, "troca_de_senha_obrigatoria", "Troque a senha temporária para continuar."
        )
    return sessao


async def exigir_sessao_com_csrf(
    sessao: Annotated[Sessao, Depends(exigir_sessao)],
    csrf: Annotated[str | None, Security(ESQUEMA_CSRF)] = None,
) -> Sessao:
    """Para mutações: declara o X-CSRF-Token no OpenAPI e o confere."""
    _conferir_csrf(csrf or "", sessao)
    return sessao


def _conferir_admin(sessao: Sessao) -> Sessao:
    if sessao.papel != "admin":
        raise ApiError(403, "papel_insuficiente", "Só o admin tem acesso a isto.")
    return sessao


async def exigir_admin(sessao: Annotated[Sessao, Depends(exigir_sessao)]) -> Sessao:
    """Só admin: 403 `papel_insuficiente` para o usuário (ADR 0015)."""
    return _conferir_admin(sessao)


async def exigir_admin_com_csrf(
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
) -> Sessao:
    """Mutação do admin: o X-CSRF-Token (pela dependência de sempre) e o papel."""
    return _conferir_admin(sessao)
