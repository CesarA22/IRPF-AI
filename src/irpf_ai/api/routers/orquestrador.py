"""Orquestrador do dossiê pelo consultor (#169).

- ``GET /v1/dossies/{id}/checklist``: o checklist esperado x recebido, DETERMINÍSTICO
  (patrimônio pelo EXIGE do Grafo 1 e e-CAC pelas regras do Verificador). Só leitura.
- ``POST /v1/dossies/{id}/orquestracao``: um passo da cadeia fila → Extrator → Classificador
  → Verificador para o dossiê, com até ``limite`` documentos por chamada e o estado de cada
  etapa. Idempotente: o cliente chama de novo até ``chamar_de_novo = false``.

Nada aqui chama LLM nem leva CPF: só refs do grafo e códigos do Grafo 1.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.classificador.gravacao import gancho
from irpf_ai.agents.orquestrador import checklist, execucao
from irpf_ai.api.deps import get_app_settings, get_db, get_graph
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.api.session import Sessao, exigir_sessao, exigir_sessao_com_csrf
from irpf_ai.checks.verificador import apontamentos, motor
from irpf_ai.checks.verificador.motor import DossieInexistenteError
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.db.documentos import PoolInsuficienteError
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines.extrator_processar import executor_local

log = get_logger("irpf_ai.api.orquestrador")

router = APIRouter(prefix="/v1", tags=["orquestrador"])

DossieId = Annotated[
    str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", description="Id do dossiê.")
]
DOSSIE_404: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "Dossiê não encontrado no Grafo 2."}
}


@router.get(
    "/dossies/{dossie_id}/checklist",
    responses=DOSSIE_404,
    dependencies=[Depends(exigir_sessao)],
)
async def ler_checklist(
    dossie_id: DossieId, graph: Annotated[GraphClient, Depends(get_graph)]
) -> checklist.Checklist:
    try:
        return await checklist.montar(graph, dossie_id)
    except DossieInexistenteError as exc:
        raise ApiError(404, "dossie_nao_encontrado", "Dossiê não encontrado no Grafo 2.") from exc


class OrquestracaoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limite: int = Field(default=10, ge=1, le=50)  # documentos por chamada


@router.post(
    "/dossies/{dossie_id}/orquestracao",
    responses={
        **DOSSIE_404,
        500: {
            "model": ErrorResponse,
            "description": "Regra fora do contrato: a rodada do Verificador não é gravada.",
        },
        503: {
            "model": ErrorResponse,
            "description": "orquestracao_indisponivel: a cadeia não roda em production, nem com "
            "uma conexão só no pool do Postgres.",
        },
    },
)
async def orquestrar(
    dossie_id: DossieId,
    corpo: OrquestracaoIn,
    _sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    graph: Annotated[GraphClient, Depends(get_graph)],
    db: Annotated[AsyncEngine, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> execucao.Orquestracao:
    """Um passo da cadeia do dossiê. Chame de novo enquanto `chamar_de_novo` for verdadeiro; com
    o extrator `em_andamento`, espere um pouco antes, porque outra chamada está com o documento.
    """
    try:
        resultado = await execucao.orquestrar(
            db, graph, dossie_id, limite=corpo.limite, ambiente=settings.app_env,
            executar_plano=executor_local(settings), classificar=gancho(db, graph),
        )  # fmt: skip
    except execucao.AmbienteRecusadoError as exc:
        raise ApiError(
            503, "orquestracao_indisponivel", "A execução encadeada não roda neste ambiente."
        ) from exc
    except PoolInsuficienteError as exc:
        raise ApiError(
            503,
            "orquestracao_indisponivel",
            "A execução encadeada precisa de ao menos 2 conexões com o Postgres.",
        ) from exc
    except DossieInexistenteError as exc:
        raise ApiError(404, "dossie_nao_encontrado", "Dossiê não encontrado no Grafo 2.") from exc
    except (motor.RegraInvalidaError, apontamentos.EvidenciaForaDoDossieError) as exc:
        # Defeito de uma regra, não do pedido: a rodada anterior do Verificador fica como está.
        log.error("orquestracao_inconsistente", erro=type(exc).__name__)
        raise ApiError(
            500,
            "verificador_inconsistente",
            "Uma regra devolveu resultado fora do contrato; a rodada do Verificador não foi "
            "gravada. Os documentos já extraídos ficam como estão.",
        ) from exc
    log.info(
        "orquestracao_passo",
        etapas={e.nome: e.estado for e in resultado.etapas},
        chamar_de_novo=resultado.chamar_de_novo,
    )
    return resultado
