"""Feedback do playground (#15): correta/incorreta e comentário, para alimentar os evals.

O comentário é texto livre de quem testa: é pseudonimizado (CPF válido vira o pseudônimo)
e limitado antes de gravar.
"""

from dataclasses import dataclass
from typing import Literal, get_args

from pydantic import SecretStr
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.db.models import chat_feedback

Avaliacao = Literal["correta", "incorreta"]
MAX_COMENTARIO = 2000


@dataclass(frozen=True, slots=True)
class FeedbackRecord:
    request_id: str
    conversation_id: str
    avaliacao: Avaliacao
    comentario: str | None = None
    autor: str | None = None  # usuário do basic auth do playground


def comentario_seguro(comentario: str | None, chave: SecretStr) -> str | None:
    """Pseudonimiza e só depois corta: cortar antes poderia deixar um CPF pela metade."""
    # U+0000 (texto colado) não cabe em TEXT do Postgres: sairia sem linha de feedback.
    texto = (comentario or "").replace("\x00", "").strip()
    if not texto:
        return None
    return pseudonimizar_texto(texto, chave)[:MAX_COMENTARIO]


async def gravar_feedback(
    engine: AsyncEngine, feedback: FeedbackRecord, *, chave: SecretStr
) -> None:
    if feedback.avaliacao not in get_args(Avaliacao):
        msg = "avaliacao precisa ser 'correta' ou 'incorreta'"
        raise ValueError(msg)
    async with engine.begin() as conn:
        await conn.execute(
            insert(chat_feedback).values(
                request_id=feedback.request_id,
                conversation_id=feedback.conversation_id,
                avaliacao=feedback.avaliacao,
                comentario=comentario_seguro(feedback.comentario, chave),
                autor=feedback.autor,
            )
        )
