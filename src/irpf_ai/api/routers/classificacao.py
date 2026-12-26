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
Secao = Annotated[int, Field(strict=True, ge=1, le=14)]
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


class Proposta(BaseModel):
    """O que o Classificador propôs (ou a abstenção), guardado para auditoria e aceite."""

    tipo_codigo: str | None
    secoes: list[int]
    camada: str | None
    confianca: float | None
    versao: str | None
    justificativa: list[str]
    fontes: list[str]
    candidatos: list[str]
    motivo: str | None


class Classificacao(BaseModel):
    """O estado atual do ``:Documento`` (proposta ou decisão) e a proposta original.

    ``status`` nulo: ainda não classificado. ``fontes`` são as refs do estado atual: as da
    correção, se houve, senão as da proposta. ``fora_do_escopo``: alguma seção com
    ``em_escopo = false`` (14), só identificada e sinalizada."""

    status: str | None
    tipo_codigo: str | None
    secoes: list[int]
    pasta: str | None
    fora_do_escopo: bool
    fontes: list[str]
    proposta: Proposta
    confirmado_por: str | None
    confirmado_em: str | None
    classificado_em: str | None


def _classificacao(r: dict[str, Any]) -> Classificacao:
    corrigido = r["status"] == "corrigido"
    proposta = Proposta(
        tipo_codigo=r["tipo_proposto"] if corrigido else r["tipo_codigo"],
        secoes=r["secoes_propostas"] if corrigido else r["secoes"],
        camada=r["camada"],
        confianca=r["confianca"],
        versao=r["versao"],
        justificativa=r["justificativa"],
        fontes=r["fontes"],
        candidatos=r["candidatos"],
        motivo=r["motivo"],
    )
    return Classificacao(
        status=r["status"],
        tipo_codigo=r["tipo_codigo"],
        secoes=r["secoes"],
        pasta=r["pasta"],
        fora_do_escopo=r["fora_do_escopo"],
        fontes=r["correcao_fontes"] if corrigido and r["correcao_fontes"] else r["fontes"],
        proposta=proposta,
        confirmado_por=r["confirmado_por"],
        confirmado_em=r["confirmado_em"],
        classificado_em=r["classificado_em"],
    )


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
    return _classificacao(r)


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
    tax = await taxonomia.do_grafo(graph)
    tipo = tax.tipos.get(body.tipo_codigo)
    if tipo is None:
        raise ApiError(422, "tipo_desconhecido", "Tipo de documento fora da taxonomia aprovada.")
    gravou = await grafo.corrigir(
        graph,
        documento_id,
        tipo_codigo=body.tipo_codigo,
        secoes=body.secoes,
        pasta=tipo.pasta,
        fora_do_escopo=bool(set(body.secoes) & tax.fora_do_escopo),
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
