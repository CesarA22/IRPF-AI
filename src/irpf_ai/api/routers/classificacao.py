"""Classificação do documento pelo consultor (#92, ADR 0008 seção 6).

- ``GET /v1/documents/{id}/classificacao``: a proposta (ou a abstenção) e a decisão, se houver.
- ``POST .../classificacao/confirmacao``: confirma a proposta que o consultor viu. Tipo e
  seções vão no corpo; se a proposta mudou no meio do caminho, 409 e nada muda.
- ``POST .../classificacao/correcao``: tipo e seções do consultor, dentro da taxonomia
  aprovada. A primeira decisão guarda a proposta original, para a métrica.
- ``GET /v1/classificacao/aceite``: a métrica de aceite sobre as decisões.

O consultor é o usuário da sessão (``confirmado_por``). Só documentos da ingestão. Nenhuma
resposta traz texto do documento, e o log não leva o usuário.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field, field_validator

from irpf_ai.agents.classificador import aceite, taxonomia
from irpf_ai.api.deps import get_graph
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.api.session import Sessao, exigir_sessao, exigir_sessao_com_csrf
from irpf_ai.graph import classificacao as grafo
from irpf_ai.graph.client import GraphClient

router = APIRouter(prefix="/v1", tags=["classificacao"])

DocumentoId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$", description="Id do documento.")]
Secao = Annotated[int, Field(ge=1, le=14)]
NAO_ENCONTRADO: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "Documento da ingestão não encontrado."}
}


def _nao_encontrado() -> ApiError:
    return ApiError(404, "documento_nao_encontrado", "Documento da ingestão não encontrado.")


class Decisao(BaseModel):
    """Tipo e seções: na confirmação, os que o consultor viu; na correção, os dele."""

    model_config = ConfigDict(extra="forbid")

    tipo_codigo: str = Field(max_length=80, pattern=r"^TD-[A-Z0-9-]+$")
    secoes: list[Secao] = Field(min_length=1, max_length=14)

    @field_validator("secoes")
    @classmethod
    def _sem_repeticao(cls, v: list[int]) -> list[int]:
        if len(set(v)) != len(v):
            raise ValueError("seção repetida")
        return sorted(v)


class Classificacao(BaseModel):
    """O que está no ``:Documento``. ``status`` nulo: ainda não classificado."""

    status: str | None
    tipo_codigo: str | None
    secoes: list[int]
    pasta: str | None
    camada: str | None
    confianca: float | None
    versao: str | None
    justificativa: list[str]
    fontes: list[str]
    candidatos: list[str]
    motivo: str | None
    tipo_proposto: str | None
    secoes_propostas: list[int]
    confirmado_por: str | None
    confirmado_em: str | None
    classificado_em: str | None


class Resultado(BaseModel):
    status: str


class AceitePorSecao(BaseModel):
    secao: int
    decididas: int
    propostas: int
    acertos: int


class Aceite(BaseModel):
    pendentes: int
    decididos: int
    com_proposta: int
    aceite_estrito: int
    tipo_aceito: int
    abstencoes_resolvidas: int
    taxa_estrita: float | None
    taxa_do_tipo: float | None
    por_camada: dict[str, tuple[int, int]]
    por_secao: list[AceitePorSecao]


@router.get(
    "/documents/{documento_id}/classificacao",
    responses=NAO_ENCONTRADO,
    dependencies=[Depends(exigir_sessao)],
)
async def ler(
    documento_id: DocumentoId, graph: Annotated[GraphClient, Depends(get_graph)]
) -> Classificacao:
    r = await grafo.ler(graph, documento_id)
    if r is None:
        raise _nao_encontrado()
    return Classificacao(**r)


@router.post(
    "/documents/{documento_id}/classificacao/confirmacao",
    responses={
        **NAO_ENCONTRADO,
        409: {"model": ErrorResponse, "description": "Sem proposta aberta com esse conteúdo."},
    },
)
async def confirmar(
    documento_id: DocumentoId,
    body: Decisao,
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    graph: Annotated[GraphClient, Depends(get_graph)],
) -> Resultado:
    r = await grafo.confirmar(graph, documento_id, body.tipo_codigo, body.secoes, sessao.usuario)
    if r is None:
        raise _nao_encontrado()
    confirmou, status = r
    if not confirmou:
        raise ApiError(
            409,
            "proposta_nao_confere",
            "Não há proposta aberta com esse tipo e essas seções: leia a classificação de novo.",
        )
    return Resultado(status=str(status))


@router.post(
    "/documents/{documento_id}/classificacao/correcao",
    responses={
        **NAO_ENCONTRADO,
        409: {"model": ErrorResponse, "description": "Documento ainda não classificado."},
        422: {"model": ErrorResponse, "description": "Tipo fora da taxonomia aprovada."},
    },
)
async def corrigir(
    documento_id: DocumentoId,
    body: Decisao,
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    graph: Annotated[GraphClient, Depends(get_graph)],
) -> Resultado:
    atual = await grafo.ler(graph, documento_id)
    if atual is None:
        raise _nao_encontrado()
    if atual["status"] is None:
        raise ApiError(409, "nao_classificado", "O documento ainda não foi classificado.")
    tipo = (await taxonomia.do_grafo(graph)).tipos.get(body.tipo_codigo)
    if tipo is None:
        raise ApiError(422, "tipo_desconhecido", "Tipo de documento fora da taxonomia aprovada.")
    gravou = await grafo.corrigir(
        graph,
        documento_id,
        tipo_codigo=body.tipo_codigo,
        secoes=body.secoes,
        pasta=tipo.pasta,
        usuario=sessao.usuario,
    )
    if not gravou:
        raise _nao_encontrado()
    return Resultado(status="corrigido")


@router.get("/classificacao/aceite", dependencies=[Depends(exigir_sessao)])
async def medir_aceite(graph: Annotated[GraphClient, Depends(get_graph)]) -> Aceite:
    m = aceite.medir(aceite.decisao(r) for r in await grafo.decisoes(graph))
    return Aceite(
        pendentes=m.pendentes,
        decididos=m.decididos,
        com_proposta=m.com_proposta,
        aceite_estrito=m.aceite_estrito,
        tipo_aceito=m.tipo_aceito,
        abstencoes_resolvidas=m.abstencoes_resolvidas,
        taxa_estrita=m.taxa_estrita,
        taxa_do_tipo=m.taxa_do_tipo,
        por_camada=m.por_camada,
        por_secao=[AceitePorSecao(**asdict(s)) for s in m.por_secao],
    )
