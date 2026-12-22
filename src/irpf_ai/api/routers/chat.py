"""`POST /v1/chat`: pergunta ao agente de respostas, com a resposta em Server-Sent Events.

Eventos (ADR 0002, seção 1): `status`, `citations`, `verification`, `token`, e por fim
exatamente um `done` (com o `AnswerResult` completo) ou um `error`. Cada frame é
`event: <tipo>` + `data: <JSON do evento>`.

A conversa é identificada por `conversation_id`. Na primeira pergunta, omita-o: o servidor
gera um e devolve no header `X-Conversation-ID`. Nas seguintes, envie o mesmo id.
"""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from irpf_ai.agents.contract import AGENT_EVENT_ADAPTER, AgentEvent
from irpf_ai.api.chat_service import ChatService
from irpf_ai.api.deps import get_app_settings, get_chat_service
from irpf_ai.api.errors import ApiError, ErrorResponse, request_id_of
from irpf_ai.api.session import RESPOSTAS_MUTACAO, exigir_sessao_com_csrf
from irpf_ai.api.sse import SSE_MEDIA_TYPE, SSEResponse, sse_frame
from irpf_ai.core.config import Settings
from irpf_ai.core.security import parece_documento
from irpf_ai.db.conversas import ConversaNaoEncontradaError, TurnoEmAndamentoError

# Exige sessão e, por ser POST, o X-CSRF-Token (#59).
router = APIRouter(
    prefix="/v1",
    tags=["chat"],
    dependencies=[Depends(exigir_sessao_com_csrf)],
    responses=RESPOSTAS_MUTACAO,
)

CONVERSATION_HEADER = "X-Conversation-ID"
TURNO_HEADER = "X-Turno-ID"
# Só ids que o próprio servidor emite (uuid4 em hex): nada de dado do cliente na chave.
_CONVERSATION_ID = r"^[0-9a-f]{32}$"
_MAX_TENTATIVAS_ID = 50
_SSE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Stream SSE: status, citations, verification, token e, por fim, done ou error.",
        "content": {SSE_MEDIA_TYPE: {"schema": {"type": "string"}}},
        "headers": {
            CONVERSATION_HEADER: {"description": "Id da conversa, para a próxima pergunta."},
            TURNO_HEADER: {"description": "Id do turno (o enviado em turno_id, ou um novo)."},
        },
    },
    404: {"model": ErrorResponse, "description": "conversation_id inexistente ou excluída."},
    409: {"model": ErrorResponse, "description": "O mesmo turno_id ainda está em andamento."},
}


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=20000, description="Pergunta em texto livre.")

    @field_validator("question")
    @classmethod
    def _sem_caractere_nulo(cls, valor: str) -> str:
        # O Postgres não guarda U+0000 em TEXT nem JSONB: a pergunta não seria auditada.
        if "\x00" in valor:
            msg = "a pergunta não pode conter o caractere nulo (U+0000)"
            raise ValueError(msg)
        return valor

    conversation_id: str | None = Field(
        default=None,
        pattern=_CONVERSATION_ID,
        description=f"Omitir na primeira pergunta; depois, o valor de `{CONVERSATION_HEADER}`.",
    )
    turno_id: str | None = Field(
        default=None,
        pattern=_CONVERSATION_ID,
        description=(
            "Hex de 32 gerado pelo cliente, único por conversa. Reenviar com o mesmo turno_id "
            "não duplica a pergunta: se já há resposta, ela é reemitida; se deu erro ou foi "
            f"interrompida, roda de novo. Devolvido em `{TURNO_HEADER}`."
        ),
    )


@router.post(
    "/chat",
    summary="Pergunta ao agente de respostas (SSE)",
    response_class=SSEResponse,
    responses=_SSE_RESPONSES,
)
async def chat(
    body: ChatRequest,
    request: Request,
    service: Annotated[ChatService, Depends(get_chat_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SSEResponse:
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="A pergunta está vazia.")
    if len(question) > settings.chat_max_question_chars:
        raise HTTPException(status_code=422, detail="A pergunta passou do tamanho máximo.")
    if body.conversation_id is None:
        conversation_id = _nova_conversa()
    elif parece_documento(body.conversation_id):  # 11+ dígitos seguidos: na dúvida, recusa
        raise HTTPException(status_code=422, detail="conversation_id inválido.")
    else:
        conversation_id = body.conversation_id
    request_id = request_id_of(request) or uuid.uuid4().hex

    # A conversa e o turno são abertos antes do stream: 404 e 409 saem como HTTP comum.
    try:
        turno = await service.iniciar(
            question,
            conversation_id=conversation_id,
            nova=body.conversation_id is None,
            turno_id=body.turno_id,
            request_id=request_id,
        )
    except ConversaNaoEncontradaError:
        raise ApiError(404, "conversa_nao_encontrada", "Conversa não encontrada.") from None
    except TurnoEmAndamentoError:
        raise ApiError(409, "turno_em_andamento", "Este turno ainda está em andamento.") from None
    return SSEResponse(
        _frames(service.stream_turno(turno)),
        headers={CONVERSATION_HEADER: conversation_id, TURNO_HEADER: turno.turno_id},
    )


def _novo_id() -> str:
    return uuid.uuid4().hex


def _nova_conversa() -> str:
    """Id para conversa nova. Cerca de 5% dos uuid4 em hex têm 11 ou mais dígitos seguidos e
    cairiam no filtro de documento da próxima pergunta: esses são descartados e gerados de novo.
    """
    for _ in range(_MAX_TENTATIVAS_ID):
        if not parece_documento(candidato := _novo_id()):
            return candidato
    msg = "não foi possível gerar um conversation_id"
    raise RuntimeError(msg)


async def _frames(eventos: AsyncIterator[AgentEvent]) -> AsyncIterator[bytes]:
    try:
        async for evento in eventos:
            yield sse_frame(evento.type, AGENT_EVENT_ADAPTER.dump_json(evento).decode())
    finally:
        aclose = getattr(eventos, "aclose", None)
        if aclose is not None:
            await aclose()
