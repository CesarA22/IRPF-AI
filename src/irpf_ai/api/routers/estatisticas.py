"""`/v1/admin/estatisticas`: uso e qualidade do agente para o painel do admin (ADR 0015, #202).

CONTRATO publicado antes da implementação: os modelos são os definitivos e a rota responde 501
`nao_implementado` até a #202 entrar. A fonte é a `turno_telemetria` (um registro por turno, com
o `TelemetriaTurno` do #215): nada de texto, nem pergunta, nem resposta, nem título.
"""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from irpf_ai.agents.answer.telemetria import ErroLLM, StatusCitado
from irpf_ai.agents.contract import AbstentionReason
from irpf_ai.api.errors import NAO_IMPLEMENTADO, ErrorResponse, nao_implementado
from irpf_ai.api.session import RESPOSTAS_ADMIN, Sessao, exigir_admin

router = APIRouter(prefix="/v1/admin", tags=["estatísticas"])

DIAS_PADRAO = 30
DIAS_MAXIMO = 366


class Latencia(BaseModel):
    """Da latência total do turno (`latencia_ms["total"]` da telemetria); null sem turnos."""

    p50: float | None
    p95: float | None


class Tokens(BaseModel):
    entrada: int
    entrada_em_cache: int
    saida: int


class Indicadores(BaseModel):
    turnos: int
    conversas: int = Field(description="Conversas com pelo menos um turno no período.")
    contas_com_uso: int
    abstencoes: int
    motivos_de_abstencao: dict[AbstentionReason, int]
    acertos_de_cache: int
    latencia_ms: Latencia
    tokens: Tokens
    custo_usd: float | None = Field(
        description="Soma do período; null se alguma chamada do período não tem preço."
    )
    erros_do_provedor: dict[ErroLLM, int] = Field(description="Por classe de erro do gateway.")
    citacoes_por_status: dict[StatusCitado, int]


class IndicadoresDaConta(Indicadores):
    usuario_id: str
    usuario: str
    nome: str
    ultimo_uso_em: datetime | None


class IndicadoresDoDia(Indicadores):
    dia: date = Field(description="Dia UTC.")


class Periodo(BaseModel):
    de: date
    ate: date = Field(description="Inclusive.")


class Estatisticas(BaseModel):
    periodo: Periodo
    geral: Indicadores
    por_usuario: list[IndicadoresDaConta] = Field(
        description="Todas as contas, também as sem uso (com zero), em ordem de nome."
    )
    por_dia: list[IndicadoresDoDia] = Field(description="Cada dia do período, em ordem.")


@router.get(
    "/estatisticas",
    summary="Uso e qualidade do agente no período (só admin)",
    responses={
        **RESPOSTAS_ADMIN,
        422: {
            "model": ErrorResponse,
            "description": f"periodo_invalido: `de` depois de `ate` ou mais de {DIAS_MAXIMO} dias.",
        },
        **NAO_IMPLEMENTADO,
    },
)
async def estatisticas(
    _sessao: Annotated[Sessao, Depends(exigir_admin)],
    de: Annotated[
        date | None,
        Query(
            description=f"Dia UTC inicial; padrão: os últimos {DIAS_PADRAO} dias, incluindo "
            f"`ate` (`ate` menos {DIAS_PADRAO - 1} dias)."
        ),
    ] = None,
    ate: Annotated[
        date | None, Query(description="Dia UTC final, inclusive; padrão: hoje.")
    ] = None,
    usuario_id: Annotated[
        str | None, Query(pattern=r"^[0-9a-f]{32}$", description="Só os turnos desta conta.")
    ] = None,
) -> Estatisticas:
    del de, ate, usuario_id
    raise nao_implementado(202)
