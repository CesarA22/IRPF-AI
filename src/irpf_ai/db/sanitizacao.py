"""Sanitização de tudo o que vai para o Postgres: CPF pseudonimizado e sem U+0000.

Aplica o sanitizador (em geral `pseudonimizar_texto`, que troca só CPF válido) a todo texto,
inclusive chaves de objetos JSON aninhados, e remove U+0000, que o Postgres não guarda em
TEXT nem JSONB.
"""

from collections.abc import Callable
from typing import Any

Sanitizer = Callable[[str], str]


def _texto(texto: str, sanitize: Sanitizer) -> str:
    # U+0000 não cabe em TEXT nem JSONB do Postgres: sairia sem linha de auditoria.
    return sanitize(texto.replace("\x00", ""))


def sanitizar_json(valor: Any, sanitize: Sanitizer) -> Any:
    if isinstance(valor, str):
        return _texto(valor, sanitize)
    if isinstance(valor, dict):
        # Chaves de JSON também vêm do agente (ex.: props de uma citação).
        return {
            (_texto(chave, sanitize) if isinstance(chave, str) else chave): sanitizar_json(
                item, sanitize
            )
            for chave, item in valor.items()
        }
    if isinstance(valor, list):
        return [sanitizar_json(item, sanitize) for item in valor]
    return valor
