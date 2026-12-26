"""Sessão do usuário único da PoC (#59): cookie httpOnly, CSRF e limite de tentativas.

- O token da sessão é aleatório (256 bits) e só vai no cookie. No Redis fica o SHA-256 dele:
  quem lê o Redis não consegue montar um cookie válido.
- A expiração é deslizante (`GETEX`): cada requisição renova `SESSION_TTL_S`. O cookie é de
  sessão (sem Max-Age): quem controla a validade é o servidor, então quem segue ativo nunca
  perde o cookie antes da hora.
- Toda mutação (POST, PUT, PATCH, DELETE) exige o header `X-CSRF-Token` igual ao token CSRF
  da sessão, comparado em tempo constante.
- Falhas de login contam por IP numa janela; passou do limite, 429 com `Retry-After`.
"""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyCookie, APIKeyHeader
from redis.asyncio import Redis

from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.core.config import Settings

# Os papéis das contas (ADR 0015): o admin faz o que o usuário faz e gerencia contas e
# estatísticas.
Papel = Literal["admin", "usuario"]

# Política de senha (ADR 0015; decisão do Maestro no #251, NIST SP 800-63B-4 para login de fator
# único): de 15 a 128 caracteres, espaço e todo Unicode imprimível aceitos, NFKC antes do hash,
# sem regra de composição nem troca periódica. A senha temporária é do sistema: aleatória, de 20+
# caracteres, de uso único, e expira em 72 h. O 422 da senha traz UM código por regra, sem ecoar
# a senha.
SENHA_MINIMA = 15
SENHA_MAXIMA = 128
TEMPORARIA_MINIMA = 20
TEMPORARIA_VALIDADE_H = 72
ErroDeSenha = Literal[
    "senha_curta",
    "senha_longa",
    "senha_comum",
    "senha_igual_usuario",
    "senha_igual_temporaria",
    "senha_igual_atual",
]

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
}
RESPOSTAS_MUTACAO: dict[int | str, dict[str, Any]] = {
    **RESPOSTAS_SESSAO,
    403: {"model": ErrorResponse, "description": "X-CSRF-Token ausente ou inválido."},
}
REQUISICAO_INVALIDA: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "validation_error: requisição inválida."}
}
RESPOSTAS_ADMIN: dict[int | str, dict[str, Any]] = {
    **RESPOSTAS_SESSAO,
    403: {
        "model": ErrorResponse,
        "description": "papel_insuficiente (só admin) ou, numa mutação, X-CSRF-Token inválido.",
    },
}


def _conferir_csrf(enviado: str, sessao: Sessao) -> None:
    if not hmac.compare_digest(enviado.encode(), sessao.csrf_token.encode()):
        raise ApiError(403, "csrf_invalido", "Token CSRF ausente ou inválido.")


async def exigir_sessao(
    request: Request,
    store: Annotated[SessionStore, Depends(get_session_store)],
    token: Annotated[str | None, Security(ESQUEMA_COOKIE)] = None,
) -> Sessao:
    """Sessão válida (401 sem ela). Numa mutação, confere também o CSRF (403), mesmo que a
    rota tenha usado esta dependência por engano no lugar de `exigir_sessao_com_csrf`."""
    sessao = await store.obter(token) if token else None
    if sessao is None:
        raise ApiError(401, "sessao_necessaria", "Sessão necessária.")
    if request.method not in METODOS_SEGUROS:
        _conferir_csrf(request.headers.get(CSRF_HEADER, ""), sessao)
    return sessao


async def exigir_sessao_com_csrf(
    sessao: Annotated[Sessao, Depends(exigir_sessao)],
    csrf: Annotated[str | None, Security(ESQUEMA_CSRF)] = None,
) -> Sessao:
    """Para mutações: declara o X-CSRF-Token no OpenAPI e o confere."""
    _conferir_csrf(csrf or "", sessao)
    return sessao


def id_da_conta(sessao: Sessao) -> str:
    """O id opaco da conta da sessão. Com o usuário único de hoje, derivado do login em
    minúsculas (a mesma conta, qualquer que seja a caixa do APP_USER); a #201 o troca pelo id
    gravado da conta (o web não deve guardá-lo entre sessões)."""
    return hashlib.sha256(f"conta:{sessao.usuario.lower()}".encode()).hexdigest()[:32]


def papel_da_sessao(sessao: Sessao) -> Papel:
    """O papel da conta da sessão. Com o usuário único de hoje, admin; a #201 guarda o papel na
    sessão (ADR 0015)."""
    del sessao
    return "admin"


def _conferir_admin(sessao: Sessao) -> Sessao:
    if papel_da_sessao(sessao) != "admin":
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
