"""`POST /v1/chat`: pergunta ao agente de respostas, com a resposta em Server-Sent Events.

Eventos (ADR 0002, seção 1): `status`, `citations`, `verification`, `token`, e por fim
exatamente um `done` ou um `error`. Cada frame é `event: <tipo>` + `data: <JSON do evento>`.
O `done` sai no perfil público (#137, `api/perfil_publico.py`): sem Cypher, custo, versões nem
latência por etapa. O completo só com o token de serviço dos evals no header `X-Evals-Token`.

A conversa é identificada por `conversation_id`. Na primeira pergunta, há dois jeitos: omiti-lo
(o servidor gera um e devolve no header `X-Conversation-ID`) ou gerá-lo no cliente e mandar
`nova_conversa: true` com o `turno_id` (#141). Assim o reenvio da primeira pergunta, depois de a
rede cair antes dos cabeçalhos, cai na mesma conversa em vez de criar outra. Nas seguintes,
envie o mesmo id, sem `nova_conversa`.
"""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from irpf_ai.agents.contract import AGENT_EVENT_ADAPTER, AgentEvent
from irpf_ai.api.chat_service import ChatService
from irpf_ai.api.deps import get_app_settings, get_chat_service
from irpf_ai.api.errors import ApiError, ErrorResponse, request_id_of
from irpf_ai.api.perfil_publico import EVALS_TOKEN_HEADER, perfil_completo, publico
from irpf_ai.api.session import RESPOSTAS_MUTACAO, Sessao, exigir_sessao_com_csrf
from irpf_ai.api.sse import SSE_MEDIA_TYPE, SSEResponse, sse_frame
from irpf_ai.core.config import Settings
from irpf_ai.core.security import id_opaco, parece_documento
from irpf_ai.db.conversas import (
    ConversaExistenteError,
    ConversaNaoEncontradaError,
    TurnoDivergenteError,
    TurnoEmAndamentoError,
)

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
_SSE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Stream SSE: status, citations, verification, token e, por fim, done ou error.",
        "content": {SSE_MEDIA_TYPE: {"schema": {"type": "string"}}},
        "headers": {
            CONVERSATION_HEADER: {"description": "Id da conversa, para a próxima pergunta."},
            TURNO_HEADER: {"description": "Id do turno (o enviado em turno_id, ou um novo)."},
        },
    },
    404: {
        "model": ErrorResponse,
        "description": "conversation_id inexistente, excluída ou de outra conta.",
    },
    409: {
        "model": ErrorResponse,
        "description": (
            "turno_em_andamento: o mesmo turno_id ainda está em andamento. "
            "turno_divergente: o turno_id já existe com outra pergunta. "
            "conversa_existente: nova_conversa com um conversation_id que já existe com outro "
            "turno inicial."
        ),
    },
}


class ChatRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"question": "Quais tipos de ativo existem e quais contribuintes os usam?"},
                {
                    "question": "E no exterior?",
                    "conversation_id": "6f1c2a9e4b7d4c0e9a3f5b8d2e1c7a4f",
                    "turno_id": "c4e8a2f6b0d94a7e8f1c3b5d7e9a0c2f",
                },
                {
                    "question": "Quais tipos de ativo existem?",
                    "conversation_id": "a7d3e9f1c5b84e2a9c6f0d8b4e1a7c3f",
                    "nova_conversa": True,
                    "turno_id": "e2b6f0a4c8d14b7e9a3c5f7d1b9e0a6c",
                },
            ]
        },
    )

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
            "Hex de 32 gerado pelo cliente, único por conversa e sem 11 ou mais dígitos "
            "seguidos (o cliente gera outro; o servidor recusa com 422, como no "
            "conversation_id). Reenviar a MESMA pergunta com o mesmo turno_id não a duplica: "
            "se já há resposta, ela é reemitida; se deu erro ou foi interrompida, roda de novo. "
            f"Outra pergunta com o mesmo turno_id dá 409. Devolvido em `{TURNO_HEADER}`."
        ),
    )
    nova_conversa: bool = Field(
        default=False,
        description=(
            "Primeira pergunta com o conversation_id gerado pelo cliente (hex de 32, como o "
            "turno_id). Exige conversation_id e turno_id. Se a conversa não existe, é criada "
            "com esse id. Se já existe com este turno_id como turno inicial, é o reenvio da "
            "primeira pergunta (idempotente). Com outro turno inicial, 409 conversa_existente. "
            "Excluída, 404."
        ),
    )

    @model_validator(mode="after")
    def _nova_conversa_com_ids(self) -> "ChatRequest":
        if self.nova_conversa and (self.conversation_id is None or self.turno_id is None):
            msg = "nova_conversa exige conversation_id e turno_id gerados pelo cliente"
            raise ValueError(msg)
        return self


@router.post(
    "/chat",
    summary="Pergunta ao agente de respostas (SSE)",
    response_class=SSEResponse,
    responses=_SSE_RESPONSES,
)
async def chat(
    body: ChatRequest,
    request: Request,
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    service: Annotated[ChatService, Depends(get_chat_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SSEResponse:
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="A pergunta está vazia.")
    if len(question) > settings.chat_max_question_chars:
        raise HTTPException(status_code=422, detail="A pergunta passou do tamanho máximo.")
    if body.conversation_id is None:
        conversation_id = _id_novo()
    elif parece_documento(body.conversation_id):  # 11+ dígitos seguidos: na dúvida, recusa
        raise HTTPException(status_code=422, detail="conversation_id inválido.")
    else:
        conversation_id = body.conversation_id
    # O turno_id vai ao banco, ao header e aos logs: a mesma regra do conversation_id.
    if body.turno_id is not None and parece_documento(body.turno_id):
        raise HTTPException(status_code=422, detail="turno_id inválido.")
    request_id = request_id_of(request) or uuid.uuid4().hex

    # A conversa e o turno são abertos antes do stream: 404 e 409 saem como HTTP comum.
    try:
        turno = await service.iniciar(
            question,
            conversation_id=conversation_id,
            nova=body.conversation_id is None or body.nova_conversa,
            turno_id=body.turno_id or _id_novo(),
            request_id=request_id,
            exigir_turno_inicial=body.nova_conversa,
            dono_id=sessao.conta_id,
        )
    except ConversaNaoEncontradaError:
        raise ApiError(404, "conversa_nao_encontrada", "Conversa não encontrada.") from None
    except ConversaExistenteError:
        raise ApiError(
            409, "conversa_existente", "Esta conversa já existe: gere outro id para começar."
        ) from None
    except TurnoEmAndamentoError:
        raise ApiError(409, "turno_em_andamento", "Este turno ainda está em andamento.") from None
    except TurnoDivergenteError:
        raise ApiError(
            409, "turno_divergente", "Este turno_id já foi usado com outra pergunta."
        ) from None
    completo = perfil_completo(request.headers.get(EVALS_TOKEN_HEADER), settings)
    return SSEResponse(
        _frames(service.stream_turno(turno), completo=completo),
        headers={CONVERSATION_HEADER: conversation_id, TURNO_HEADER: turno.turno_id},
    )


def _novo_id() -> str:
    return uuid.uuid4().hex


def _id_novo() -> str:
    """conversation_id ou turno_id gerado aqui: nunca com cara de documento."""
    return id_opaco(lambda: _novo_id())


async def _frames(
    eventos: AsyncIterator[AgentEvent], *, completo: bool = False
) -> AsyncIterator[bytes]:
    try:
        async for evento in eventos:
            if completo:
                yield sse_frame(evento.type, AGENT_EVENT_ADAPTER.dump_json(evento).decode())
            else:
                saida = publico(evento)
                yield sse_frame(saida.type, saida.model_dump_json())
    finally:
        aclose = getattr(eventos, "aclose", None)
        if aclose is not None:
            await aclose()
