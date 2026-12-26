"""Orquestrador do dossiê pelo consultor (#169).

- ``GET /v1/dossies/{id}/checklist``: o checklist esperado x recebido, DETERMINÍSTICO
  (patrimônio pelo EXIGE do Grafo 1 e e-CAC pelas regras do Verificador). Só leitura.

Nada aqui chama LLM nem leva CPF: só refs do grafo e códigos do Grafo 1.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path

from irpf_ai.agents.orquestrador import checklist
from irpf_ai.api.deps import get_graph
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.api.session import exigir_sessao
from irpf_ai.checks.verificador.motor import DossieInexistenteError
from irpf_ai.graph.client import GraphClient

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
