"""Acesso à API por HTTP Basic (provisório, até a sessão do #59).

Negação por padrão: toda rota exige credencial, inclusive `/docs`, `/openapi.json` e as que
forem criadas depois. As exceções são só `/health` e `/ready` (healthcheck e smoke) e o
`/playground`, que tem o próprio Basic. Comparação em tempo constante; sem credencial
válida, 401 com `WWW-Authenticate`. Usuário e senha nunca vão para log nem resposta.
"""

import base64
import binascii
import hmac

from starlette.types import ASGIApp, Receive, Scope, Send

from irpf_ai.api.errors import error_response
from irpf_ai.core.logging import get_logger

log = get_logger(__name__)

ABERTAS = frozenset({"/health", "/ready"})
PREFIXOS_COM_ACESSO_PROPRIO = ("/playground",)
WWW_AUTHENTICATE = 'Basic realm="IRPF-AI", charset="UTF-8"'


def _credenciais(scope: Scope) -> tuple[bytes, bytes] | None:
    for nome, valor in scope.get("headers", ()):
        if nome == b"authorization":
            esquema, _, dados = bytes(valor).partition(b" ")
            if esquema.lower() != b"basic":
                return None
            try:
                decodificado = base64.b64decode(dados.strip(), validate=True)
            except (binascii.Error, ValueError):
                return None
            usuario, separador, senha = decodificado.partition(b":")
            return (usuario, senha) if separador else None
    return None


def _livre(caminho: str) -> bool:
    if caminho in ABERTAS:
        return True
    return any(
        caminho == prefixo or caminho.startswith(prefixo + "/")
        for prefixo in PREFIXOS_COM_ACESSO_PROPRIO
    )


class BasicAuthMiddleware:
    def __init__(self, app: ASGIApp, *, usuario: str, senha: str) -> None:
        self.app = app
        self._usuario = usuario.encode("utf-8")
        self._senha = senha.encode("utf-8")

    def _valida(self, scope: Scope) -> bool:
        enviadas = _credenciais(scope)
        if enviadas is None:
            return False
        # As duas comparações rodam sempre (sem curto-circuito), em tempo constante.
        usuario_ok = hmac.compare_digest(enviadas[0], self._usuario)
        senha_ok = hmac.compare_digest(enviadas[1], self._senha)
        return usuario_ok and senha_ok

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or _livre(scope.get("path", "")) or self._valida(scope):
            await self.app(scope, receive, send)
            return
        log.warning("acesso_negado")  # sem caminho cru, usuário nem senha
        request_id = scope.get("state", {}).get("request_id")
        response = error_response(
            401,
            "Autenticação necessária.",
            request_id=request_id if isinstance(request_id, str) else None,
            headers={"WWW-Authenticate": WWW_AUTHENTICATE},
        )
        await response(scope, receive, send)
