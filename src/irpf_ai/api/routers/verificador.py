"""Verificador do dossiê pelo consultor (#132, parte 2).

- ``POST /v1/dossies/{id}/verificacoes``: roda as verificações do Grafo 1 que têm regra e
  grava os apontamentos (motor + ``apontamentos.gravar``). A resposta traz também o que foi
  só sinalizado (elemento proposto), rejeitado ou inconclusivo: isso não vira pendência.
- ``GET /v1/dossies/{id}/apontamentos``: as pendências gravadas (por padrão, só as vigentes),
  com refs, base legal, valores comparados e documentos que as fundamentam.
- ``POST /v1/apontamentos/{id}/decisao``: confirma ou descarta um apontamento vigente. O
  descarte exige motivo. O consultor é o usuário da sessão (``confirmado_por``). No apontamento
  de situação ``sinalizado`` (ADR 0014: atenção humana, não pendência), confirmar é marcar
  "ciente".
- ``GET /v1/verificador/precisao``: confirmados sobre decididos, por verificação. Os
  ``sinalizado`` ficam fora da precisão e são contados à parte, em ``atencao``.

Nada aqui chama LLM: a explicação é a montada pelo código da regra. O motivo digitado passa
pela pseudonimização de CPF antes de ir ao grafo, e o log não leva o usuário nem o motivo.
"""

from __future__ import annotations

import json
from contextlib import suppress
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from irpf_ai.api.deps import get_app_settings, get_graph
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.api.session import Sessao, exigir_sessao, exigir_sessao_com_csrf
from irpf_ai.checks.verificador import apontamentos, decisoes, motor
from irpf_ai.checks.verificador import regras as _regras  # noqa: F401  (registra as regras no motor)
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import pseudonimizar_documento
from irpf_ai.graph.client import GraphClient

router = APIRouter(prefix="/v1", tags=["verificador"])
log = get_logger(__name__)

DossieId = Annotated[
    str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", description="Id do dossiê.")
]
ApontamentoId = Annotated[str, Path(pattern=r"^[0-9a-f]{64}$", description="Id do apontamento.")]
DOSSIE_404: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "Dossiê não encontrado no Grafo 2."}
}


RODADAS_SEGUIDAS = 3  # leituras do dossiê antes de desistir, se outras rodadas gravarem no meio


def _dossie_nao_encontrado() -> ApiError:
    return ApiError(404, "dossie_nao_encontrado", "Dossiê não encontrado no Grafo 2.")


class _Saida(BaseModel):
    model_config = ConfigDict(frozen=True)


class VerificacaoOut(_Saida):
    codigo: str
    nome: str
    tipo: str
    status: str
    implementada: bool
    vigente: bool
    versao_regra: str | None
    suspensa: bool = False  # achado suprimido: documentos do dossiê não carregados (#347)


class AvisoDossieOut(_Saida):
    """Resultado único do dossiê sem documentos carregados: não é pendência (#347)."""

    ref: str
    mensagem: str
    suprimidos: dict[str, int]


class AchadoOut(_Saida):
    """Um resultado da rodada. ``sinalizacoes``: ``proposto`` ou ``rejeitado`` quando o achado
    usa elemento do Grafo 1 que não está aprovado."""

    id: str
    verificacao: str
    alvo: str
    situacao: str
    explicacao: str
    motivo: str | None
    refs: list[str]
    documentos: list[str]
    base_legal: list[str]
    base_legal_pendente: bool
    base_legal_proposta: list[str]
    valores: list[dict[str, Any]]
    sinalizacoes: list[str]
    motivos: list[str]
    base_legal_ignorada: list[str]
    versao_regra: str


class Rodada(_Saida):
    dossie: str
    ano_calendario: int | None
    versao_motor: str
    verificacoes: list[VerificacaoOut]
    gravados: int
    encerrados: int
    apontamentos: list[AchadoOut]
    sinalizados: list[AchadoOut]
    rejeitados: list[AchadoOut]
    inconclusivos: list[AchadoOut]
    documentos_nao_carregados: AvisoDossieOut | None = None


class ApontamentoOut(_Saida):
    """Uma pendência gravada no Grafo 2, com a decisão humana (``aberto`` até alguém
    decidir) e a vigência (encerrada quando a rodada seguinte não a repetiu)."""

    id: str
    verificacao: str
    alvo: str
    situacao: str
    explicacao: str
    refs: list[str]
    documentos: list[str]
    base_legal: list[str]
    base_legal_pendente: bool
    base_legal_proposta: list[str]
    valores: list[dict[str, Any]]
    vigente: bool
    encerrado_em: str | None
    motivo_encerramento: str | None
    decisao: str
    motivo_decisao: str | None
    confirmado_por: str | None
    decidido_em: str | None
    versao_carga: str | None
    versao_regra: str | None
    atualizado_em: str | None


class DecisaoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decisao: Literal["confirmado", "descartado"]
    motivo: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _motivo_no_descarte(self) -> DecisaoIn:
        motivo = (self.motivo or "").strip() or None
        if self.decisao == "descartado" and motivo is None:
            raise ValueError("o descarte exige motivo")
        object.__setattr__(self, "motivo", motivo)
        return self


class DecisaoOut(_Saida):
    id: str
    decisao: str


def _achado(r: motor.Resultado) -> AchadoOut:
    a = r.achado
    return AchadoOut(
        id=r.id,
        verificacao=a.verificacao,
        alvo=a.alvo,
        situacao=a.situacao,
        explicacao=a.explicacao,
        motivo=a.motivo,
        refs=list(a.citacoes),
        documentos=list(a.documentos_confrontados),
        base_legal=list(r.base_legal),
        base_legal_pendente=r.base_legal_pendente,
        base_legal_proposta=list(r.base_legal_proposta),
        valores=[v.model_dump(mode="json") for v in a.valores],
        sinalizacoes=list(r.sinalizacoes),
        motivos=list(r.motivos),
        base_legal_ignorada=list(r.base_legal_ignorada),
        versao_regra=r.versao_regra,
    )


def _apontamento(a: dict[str, Any]) -> ApontamentoOut:
    return ApontamentoOut(
        id=a["id"],
        verificacao=a["verificacao_codigo"],
        alvo=a["alvo"],
        situacao=a["situacao"],
        explicacao=a["explicacao"],
        refs=list(a["refs"] or []),
        documentos=[f"Documento:{h}" for h in a["documentos"]],
        base_legal=list(a["base_legal"] or []),
        base_legal_pendente=bool(a.get("base_legal_pendente", not a["base_legal"])),
        base_legal_proposta=list(a.get("base_legal_proposta") or []),
        valores=json.loads(a["valores_json"] or "[]"),
        vigente=bool(a["vigente"]),
        encerrado_em=a["encerrado_em"],
        motivo_encerramento=a["motivo_encerramento"],
        decisao=a["decisao"] or "aberto",
        motivo_decisao=a["motivo_decisao"],
        confirmado_por=a["confirmado_por"],
        decidido_em=a["decidido_em"],
        versao_carga=a["versao_carga"],
        versao_regra=a["versao_regra"],
        atualizado_em=a["atualizado_em"],
    )


async def _rodar_e_gravar(
    graph: GraphClient, dossie_id: str
) -> tuple[motor.Relatorio, apontamentos.Gravacao]:
    """Se outra rodada gravou enquanto esta lia (um clique duplo, a orquestração), lê de novo."""
    for _ in range(RODADAS_SEGUIDAS):
        relatorio = await motor.rodar(graph, dossie_id)
        with suppress(apontamentos.RodadaUltrapassadaError):
            return relatorio, await apontamentos.gravar(graph, relatorio)
    raise ApiError(
        409,
        "verificacao_concorrente",
        "Outras verificações deste dossiê gravaram durante esta; nada foi gravado. Rode de novo.",
    )


@router.post(
    "/dossies/{dossie_id}/verificacoes",
    responses={
        **DOSSIE_404,
        409: {
            "model": ErrorResponse,
            "description": "verificacao_concorrente: outras rodadas gravaram durante esta.",
        },
        500: {"model": ErrorResponse, "description": "Regra fora do contrato; nada gravado."},
    },
)
async def rodar(
    dossie_id: DossieId,
    _sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    graph: Annotated[GraphClient, Depends(get_graph)],
) -> Rodada:
    try:
        relatorio, gravacao = await _rodar_e_gravar(graph, dossie_id)
    except motor.DossieInexistenteError as exc:
        raise _dossie_nao_encontrado() from exc
    except (motor.RegraInvalidaError, apontamentos.EvidenciaForaDoDossieError) as exc:
        # Defeito de uma regra, não do pedido: a rodada anterior fica como estava.
        log.error("verificador_inconsistente", erro=type(exc).__name__)
        raise ApiError(
            500,
            "verificador_inconsistente",
            "Uma regra devolveu resultado fora do contrato; nada foi gravado.",
        ) from exc
    log.info(
        "verificador_rodada",
        gravados=gravacao.gravados,
        encerrados=gravacao.encerrados,
        sinalizados=len(relatorio.sinalizados),
        inconclusivos=len(relatorio.inconclusivos),
        documentos_nao_carregados=relatorio.documentos_nao_carregados is not None,
    )
    return Rodada(
        dossie=relatorio.dossie,
        ano_calendario=relatorio.ano_calendario,
        versao_motor=relatorio.versao_motor,
        verificacoes=[
            VerificacaoOut(
                codigo=v.codigo,
                nome=v.nome,
                tipo=v.tipo,
                status=v.status,
                implementada=v.implementada,
                vigente=v.vigente,
                versao_regra=v.versao_regra,
                suspensa=v.suspensa,
            )
            for v in relatorio.verificacoes
        ],
        gravados=gravacao.gravados,
        encerrados=gravacao.encerrados,
        apontamentos=[_achado(r) for r in relatorio.apontamentos],
        sinalizados=[_achado(r) for r in relatorio.sinalizados],
        rejeitados=[_achado(r) for r in relatorio.rejeitados],
        inconclusivos=[_achado(r) for r in relatorio.inconclusivos],
        documentos_nao_carregados=None
        if (aviso := relatorio.documentos_nao_carregados) is None
        else AvisoDossieOut(
            ref=aviso.ref, mensagem=aviso.mensagem, suprimidos=dict(aviso.suprimidos)
        ),
    )


@router.get(
    "/dossies/{dossie_id}/apontamentos",
    responses=DOSSIE_404,
    dependencies=[Depends(exigir_sessao)],
)
async def listar(
    dossie_id: DossieId,
    graph: Annotated[GraphClient, Depends(get_graph)],
    vigentes: Annotated[bool, Query(description="Só os vigentes (padrão).")] = True,
) -> list[ApontamentoOut]:
    lidos = await decisoes.listar(graph, dossie_id, so_vigentes=vigentes)
    if lidos is None:
        raise _dossie_nao_encontrado()
    return [_apontamento(a) for a in lidos]


@router.post(
    "/apontamentos/{apontamento_id}/decisao",
    responses={
        404: {"model": ErrorResponse, "description": "Apontamento não encontrado."},
        409: {"model": ErrorResponse, "description": "Apontamento encerrado."},
    },
)
async def decidir(
    apontamento_id: ApontamentoId,
    body: DecisaoIn,
    sessao: Annotated[Sessao, Depends(exigir_sessao_com_csrf)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    graph: Annotated[GraphClient, Depends(get_graph)],
) -> DecisaoOut:
    motivo = (
        pseudonimizar_documento(body.motivo, settings.pseudonimo_key)
        if body.motivo is not None
        else None
    )
    r = await decisoes.decidir(graph, apontamento_id, body.decisao, motivo, sessao.usuario)
    if r is None:
        raise ApiError(404, "apontamento_nao_encontrado", "Apontamento não encontrado.")
    decidiu, atual = r
    if not decidiu:
        raise ApiError(
            409,
            "apontamento_encerrado",
            "O apontamento foi encerrado por uma rodada posterior: não há o que decidir.",
        )
    log.info("verificador_decisao", decisao=atual)
    return DecisaoOut(id=apontamento_id, decisao=atual)


@router.get("/verificador/precisao", dependencies=[Depends(exigir_sessao)])
async def medir_precisao(graph: Annotated[GraphClient, Depends(get_graph)]) -> decisoes.Precisao:
    return await decisoes.precisao(graph)
