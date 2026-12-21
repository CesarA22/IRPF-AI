"""Sessão do usuário único da PoC (#59): cookie httpOnly, CSRF e limite de tentativas.

- O token da sessão é aleatório (256 bits) e só vai no cookie. No Redis fica o SHA-256 dele:
  quem lê o Redis não consegue montar um cookie válido.
- A expiração é deslizante (`GETEX`): cada requisição renova `SESSION_TTL_S`.
- Toda mutação (POST, PUT, PATCH, DELETE) exige o header `X-CSRF-Token` igual ao token CSRF
  da sessão, comparado em tempo constante.
- Falhas de login contam por IP numa janela; passou do limite, 429 com `Retry-After`.
"""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import Depends, HTTPException, Request
from redis.asyncio import Redis

from irpf_ai.core.config import Settings

COOKIE_SESSAO = "irpf_sessao"
CSRF_HEADER = "X-CSRF-Token"
METODOS_SEGUROS = frozenset({"GET", "HEAD", "OPTIONS"})
_PREFIXO_SESSAO = "sessao:"
_PREFIXO_FALHAS = "login:falhas:"


@dataclass(frozen=True, slots=True)
class Sessao:
    usuario: str
    csrf_token: str
    token: str  # o valor do cookie (para encerrar a sessão)


class SessionStore(Protocol):
    async def criar(self, usuario: str) -> Sessao: ...

    async def obter(self, token: str) -> Sessao | None: ...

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

    async def criar(self, usuario: str) -> Sessao:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        dados = json.dumps({"usuario": usuario, "csrf": csrf})
        await self._redis.set(_PREFIXO_SESSAO + _hash(token), dados, ex=self._ttl_s)
        return Sessao(usuario=usuario, csrf_token=csrf, token=token)

    async def obter(self, token: str) -> Sessao | None:
        bruto = await self._redis.getex(_PREFIXO_SESSAO + _hash(token), ex=self._ttl_s)
        if bruto is None:
            return None
        dados = json.loads(bruto)
        return Sessao(usuario=dados["usuario"], csrf_token=dados["csrf"], token=token)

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


def credenciais_validas(settings: Settings, usuario: str, senha: str) -> bool:
    """Compara em tempo constante. Sem APP_USER/APP_PASSWORD, ninguém entra."""
    if settings.app_user is None or settings.app_password is None:
        return False
    usuario_ok = hmac.compare_digest(usuario.encode(), settings.app_user.encode())
    senha_ok = hmac.compare_digest(
        senha.encode(), settings.app_password.get_secret_value().encode()
    )
    return usuario_ok and senha_ok


def get_session_store(request: Request) -> SessionStore:
    store: SessionStore = request.app.state.sessions
    return store


async def exigir_sessao(
    request: Request, store: Annotated[SessionStore, Depends(get_session_store)]
) -> Sessao:
    """Sessão válida; nas mutações, também o token CSRF. 401 sem sessão, 403 sem CSRF."""
    token = request.cookies.get(COOKIE_SESSAO)
    sessao = await store.obter(token) if token else None
    if sessao is None:
        raise HTTPException(status_code=401, detail="Sessão necessária.")
    if request.method not in METODOS_SEGUROS:
        enviado = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(enviado.encode(), sessao.csrf_token.encode()):
            raise HTTPException(status_code=403, detail="Token CSRF ausente ou inválido.")
    return sessao
