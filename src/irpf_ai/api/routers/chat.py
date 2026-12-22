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
from irpf_ai.api.errors import request_id_of
from irpf_ai.api.session import RESPOSTAS_MUTACAO, exigir_sessao_com_csrf
from irpf_ai.api.sse import SSE_MEDIA_TYPE, SSEResponse, sse_frame
from irpf_ai.core.config import Settings
from irpf_ai.core.security import parece_documento

# Exige sessão e, por ser POST, o X-CSRF-Token (#59).
router = APIRouter(
    prefix="/v1",
    tags=["chat"],
    dependencies=[Depends(exigir_sessao_com_csrf)],
    responses=RESPOSTAS_MUTACAO,
)

CONVERSATION_HEADER = "X-Conversation-ID"
# Só ids que o próprio servidor emite (uuid4 em hex): nada de dado do cliente na chave.
_CONVERSATION_ID = r"^[0-9a-f]{32}$"
_MAX_TENTATIVAS_ID = 50
_SSE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Stream SSE: status, citations, verification, token e, por fim, done ou error.",
        "content": {SSE_MEDIA_TYPE: {"schema": {"type": "string"}}},
        "headers": {
            CONVERSATION_HEADER: {"description": "Id da conversa, para a próxima pergunta."}
        },
    }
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

    eventos = service.stream(question, conversation_id=conversation_id, request_id=request_id)
    return SSEResponse(_frames(eventos), headers={CONVERSATION_HEADER: conversation_id})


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
