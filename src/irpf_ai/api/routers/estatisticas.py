"""`/v1/admin/estatisticas`: uso e qualidade do agente para o painel do admin (ADR 0015, #202).

CONTRATO publicado antes da implementação: os modelos são os definitivos e a rota responde 501
`nao_implementado` até a #202 entrar. A fonte é a `turno_telemetria` (um registro por turno, com
o `TelemetriaTurno` do #215): nada de texto, nem pergunta, nem resposta, nem título. Os dias são
os de Brasília (`America/Sao_Paulo`): a pergunta das 21h30 conta no dia em que foi feita.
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
FUSO = "America/Sao_Paulo"


class Latencia(BaseModel):
    """Da latência total do turno (`latencia_ms["total"]` da telemetria); null sem turnos."""

    p50: float | None
    p95: float | None


class Tokens(BaseModel):
    """Só dos turnos medidos (ver `turnos_sem_medicao`)."""

    entrada: int
    entrada_em_cache: int
    saida: int


class Indicadores(BaseModel):
    """Os mapas trazem só as chaves que ocorreram (a ausência é zero entre os turnos medidos)."""

    turnos: int
    conversas: int = Field(description="Conversas com pelo menos um turno no período.")
    contas_com_uso: int
    turnos_sem_medicao: int = Field(
        description="Turnos gravados antes da telemetria (#215, #252): entram em `turnos`, mas "
        "não em tokens, custo nem erros, que nunca contam ausência de medição como zero."
    )
    abstencoes: int
    motivos_de_abstencao: dict[AbstentionReason, int]
    acertos_de_cache: int
    confianca_mediana: float | None = Field(
        description="Mediana da confiança das respostas, sem as abstenções; null sem respostas."
    )
    latencia_ms: Latencia
    tokens: Tokens
    custo_usd: float = Field(
        description="Soma do custo das chamadas COM preço dos turnos medidos (0 sem chamadas)."
    )
    chamadas_sem_preco: int = Field(
        description="Chamadas medidas sem preço, fora de `custo_usd` (a tela diz quantas)."
    )
    erros_do_provedor: dict[ErroLLM, int] = Field(description="Por classe de erro do gateway.")
    citacoes_por_status: dict[StatusCitado, int]


class IndicadoresDaConta(Indicadores):
    usuario_id: str
    usuario: str
    nome: str
    ultimo_uso_em: datetime | None = Field(
        description="O último turno da conta DE SEMPRE, não só do período; null se nunca usou."
    )


class IndicadoresDoDia(Indicadores):
    dia: date = Field(description=f"Dia de Brasília ({FUSO}).")


class Periodo(BaseModel):
    de: date = Field(description=f"Dia de Brasília ({FUSO}).")
    ate: date = Field(description=f"Dia de Brasília ({FUSO}), inclusive.")


class Estatisticas(BaseModel):
    periodo: Periodo
    geral: Indicadores
    por_usuario: list[IndicadoresDaConta] = Field(
        description="Todas as contas, também as sem uso (com zero), em ordem de nome; com "
        "`usuario_id`, só essa conta."
    )
    por_dia: list[IndicadoresDoDia] = Field(
        description="Todos os dias do intervalo, em ordem, também os sem uso (com zero)."
    )


@router.get(
    "/estatisticas",
    summary="Uso e qualidade do agente no período (só admin)",
    responses={
        **RESPOSTAS_ADMIN,
        404: {"model": ErrorResponse, "description": "usuario_nao_encontrado (`usuario_id`)."},
        422: {
            "model": ErrorResponse,
            "description": f"periodo_invalido: `de` depois de `ate` ou mais de {DIAS_MAXIMO} "
            "dias; ou validation_error.",
        },
        **NAO_IMPLEMENTADO,
    },
)
async def estatisticas(
    _sessao: Annotated[Sessao, Depends(exigir_admin)],
    de: Annotated[
        date | None,
        Query(
            description=f"Dia de Brasília inicial; padrão: os últimos {DIAS_PADRAO} dias, "
            f"incluindo `ate` (`ate` menos {DIAS_PADRAO - 1} dias)."
        ),
    ] = None,
    ate: Annotated[
        date | None,
        Query(description=f"Dia de Brasília final, inclusive; padrão: hoje em {FUSO}."),
    ] = None,
    usuario_id: Annotated[
        str | None,
        Query(
            pattern=r"^[0-9a-f]{32}$",
            description="Só os turnos desta conta: `geral` e `por_dia` dela, e `por_usuario` só "
            "com ela. Id desconhecido: 404.",
        ),
    ] = None,
) -> Estatisticas:
    del de, ate, usuario_id
    raise nao_implementado(202)
