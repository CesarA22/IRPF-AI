"""`GET /v1/compartilhados/{token}`: o link público somente leitura de uma conversa (#59).

É a ÚNICA rota /v1 sem sessão. O token tem 256 bits aleatórios; o conteúdo é o snapshot
congelado no compartilhar, sem custo, Cypher, verificação, request_id nem ids internos, e
com os pseudônimos de CPF trocados por `[CPF]`. Revogado, inexistente ou de conversa
excluída: 404, sem distinguir os casos.
"""

import asyncio
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Final, Literal

import structlog
from fastapi import APIRouter, Depends, Path, Response
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes import vetorial
from irpf_ai.api.deps import get_db, get_graph
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.api.publico import refs_literais, retrato_vigente
from irpf_ai.db import conversas as repo
from irpf_ai.graph.client import GraphClient

router = APIRouter(prefix="/v1", tags=["compartilhados"])
log = structlog.get_logger(__name__)

TIMEOUT_GRAFO_S: Final = 2.0  # o driver insiste por mais tempo; a página não espera por ele

# Token malformado também dá 404: o formato não é revelado.
Token = Annotated[str, Path(description="Token do link (o web monta /c/{token}).")]


class CitacaoPublica(BaseModel):
    ref: str
    label: str
    texto: str | None = None
    status: Literal["aprovado", "proposto"] | None = None


class MensagemPublica(BaseModel):
    papel: Literal["user", "assistant"]
    conteudo: str
    resumida: bool = Field(
        default=False,
        description=(
            "Pergunta do usuário: no link público sai só a versão segura (termos de assunto e "
            "códigos) ou a indicação de omitida, nunca o texto digitado."
        ),
    )
    criada_em: datetime
    citacoes: list[CitacaoPublica]


class Compartilhado(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "titulo": "Ativos no exterior do titular",
                    "compartilhado_em": "2026-12-22T13:12:00Z",
                    "mensagens": [
                        {
                            "papel": "user",
                            "conteudo": "Pergunta sobre ativos, exterior",
                            "resumida": True,
                            "criada_em": "2026-12-22T13:05:00Z",
                            "citacoes": [],
                        },
                        {
                            "papel": "assistant",
                            "conteudo": "O titular declarou 1 conta corrente no exterior.",
                            "criada_em": "2026-12-22T13:05:03Z",
                            "citacoes": [
                                {
                                    "ref": "TipoItem:06-01",
                                    "label": "TipoItem",
                                    "texto": "Conta corrente no exterior",
                                    "status": "aprovado",
                                }
                            ],
                        },
                    ],
                }
            ]
        }
    )

    titulo: str
    compartilhado_em: datetime
    mensagens: list[MensagemPublica]


def _nao_encontrado() -> ApiError:
    return ApiError(404, "compartilhamento_nao_encontrado", "Link não encontrado.")


@router.get(
    "/compartilhados/{token}",
    summary="Conversa compartilhada (pública, somente leitura)",
    responses={404: {"model": ErrorResponse, "description": "Link inexistente ou revogado."}},
)
async def compartilhado(
    token: Token,
    response: Response,
    db: Annotated[AsyncEngine, Depends(get_db)],
    graph: Annotated[GraphClient, Depends(get_graph)],
) -> Compartilhado:
    # O gravado passa pela máscara vigente na leitura (#194): link antigo não sai com vazamento
    # de máscara já corrigida. A citação literal é conferida com o grafo de agora (#267).
    async def projetar(gravado: dict[str, Any], perguntas: list[str]) -> dict[str, Any]:
        relidos = await _reler(graph, refs_literais(gravado))
        return retrato_vigente(gravado, perguntas, relidos)

    snapshot = await repo.obter_compartilhado(db, token, projetar) if _token_valido(token) else None
    if snapshot is None:
        raise _nao_encontrado()
    # Nada de cache em proxy nem indexação: o link pode ser revogado a qualquer momento.
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return Compartilhado.model_validate(snapshot)


async def _reler(graph: GraphClient, refs: Sequence[str]) -> list[vetorial.Texto]:
    """Sem resposta do grafo, nenhum dispositivo volta, e a citação sai mascarada como o resto."""
    if not refs:
        return []
    try:
        async with asyncio.timeout(TIMEOUT_GRAFO_S):
            return await vetorial.reler(Consultas(graph, timeout_s=TIMEOUT_GRAFO_S), refs)
    except (Neo4jError, DriverError, OSError, TimeoutError) as exc:
        log.warning("compartilhado_sem_grafo", erro=type(exc).__name__)
        return []


def _token_valido(token: str) -> bool:
    return len(token) == 43 and all(c.isalnum() or c in "-_" for c in token) and token.isascii()
