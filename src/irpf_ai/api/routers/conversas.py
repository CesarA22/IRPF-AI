"""`/v1/conversas`: listar, obter, renomear, arquivar, excluir e restaurar (#59); fixar e exportar
são CONTRATO do ADR 0015 (#203) e respondem 501 até a implementação entrar.

Tudo exige sessão; as mutações, também o X-CSRF-Token. Contrato combinado com o Vitral:
`atualizada_em` só muda com turno novo; datas em ISO 8601 UTC; erros com código estável
(`conversa_nao_encontrada`, `cursor_invalido`).
"""

import unicodedata
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.config import JsonDict
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.contract import Citation, ClaimOut, Tabela, VerificationStep
from irpf_ai.api.deps import get_app_settings, get_db
from irpf_ai.api.errors import NAO_IMPLEMENTADO, ApiError, ErrorResponse, nao_implementado
from irpf_ai.api.perfil_publico import passo_publico
from irpf_ai.api.publico import snapshot_publico
from irpf_ai.api.session import (
    REQUISICAO_INVALIDA,
    RESPOSTAS_MUTACAO,
    RESPOSTAS_SESSAO,
    Sessao,
    exigir_sessao,
    exigir_sessao_com_csrf,
)
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_preservando
from irpf_ai.db import conversas as repo

router = APIRouter(
    prefix="/v1",
    tags=["conversas"],
    dependencies=[Depends(exigir_sessao)],
    responses=RESPOSTAS_SESSAO,
)

# A sessão de quem pede: toda rota só alcança as conversas da própria conta (#201).
Dono = Annotated[Sessao, Depends(exigir_sessao)]
ConversaId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$", description="Id da conversa.")]
TituloOrigem = Literal["provisorio", "automatico", "manual"]
NAO_ENCONTRADA: dict[int | str, dict[str, Any]] = {
    404: {
        "model": ErrorResponse,
        "description": "Conversa não encontrada (também a de outra conta).",
    }
}


def _nao_encontrada() -> ApiError:
    return ApiError(404, "conversa_nao_encontrada", "Conversa não encontrada.")


class ConversaResumo(BaseModel):
    id: str
    titulo: str
    titulo_origem: TituloOrigem
    arquivada: bool
    compartilhada: bool
    fixada: bool = Field(
        description="Fixada no topo da lista (ADR 0015). Sempre falso até a #203 entrar."
    )
    criada_em: datetime
    atualizada_em: datetime = Field(description="Só muda com turno novo.")


class ConversaItem(ConversaResumo):
    trecho: str | None = Field(
        default=None, description="Trecho em volta do termo, quando `q` casa no conteúdo."
    )


# Fictício e de baixa entropia (o gitleaks lê o histórico); 43 caracteres, como os reais.
TOKEN_EXEMPLO = "exemplo-de-token-do-link-publico-nao-real--"  # noqa: S105 (fictício)
# Sem None nos exemplos: o FastAPI tira os nulos do /openapi.json servido, e um campo
# obrigatório sumiria do exemplo que o Vitral usa.
_ITEM_EXEMPLO: JsonDict = {
    "id": "6f1c2a9e4b7d4c0e9a3f5b8d2e1c7a4f",
    "titulo": "Ativos no exterior do titular",
    "titulo_origem": "automatico",
    "arquivada": False,
    "compartilhada": False,
    "fixada": False,
    "criada_em": "2026-12-22T13:05:00Z",
    "atualizada_em": "2026-12-22T13:07:12Z",
}


class ListaConversas(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "itens": [{**_ITEM_EXEMPLO, "trecho": "...contas no exterior em 31/12..."}],
                    "proximo_cursor": "exemplo-de-cursor-opaco",
                }
            ]
        }
    )

    itens: list[ConversaItem]
    proximo_cursor: str | None


class Mensagem(BaseModel):
    id: int
    turno_id: str
    papel: Literal["user", "assistant"]
    conteudo: str
    criada_em: datetime
    request_id: str | None = None
    # Só na do user:
    estado: Literal["pendente", "respondida", "erro", "interrompida"] | None = None
    erro_codigo: str | None = None
    # Só na do assistant (as mesmas estruturas do evento done):
    afirmacoes: list[ClaimOut] | None = None
    citacoes: list[Citation] | None = None
    verificacao: list[VerificationStep] | None = None
    confianca: float | None = None
    abstencao: str | None = None
    tabelas: list[Tabela] | None = None


class Compartilhamento(BaseModel):
    token: str
    criado_em: datetime


class ConversaDetalhe(ConversaResumo):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    **_ITEM_EXEMPLO,
                    "compartilhada": True,  # coerente com o link ativo do exemplo
                    "mensagens": [
                        {
                            "id": 1,
                            "turno_id": "a3d9c1e07b5f4e2d8c6a1b0f9e8d7c6b",
                            "papel": "user",
                            "conteudo": "Quais ativos no exterior o titular declarou?",
                            "criada_em": "2026-12-22T13:05:00Z",
                            "estado": "respondida",
                        },
                        {
                            "id": 2,
                            "turno_id": "a3d9c1e07b5f4e2d8c6a1b0f9e8d7c6b",
                            "papel": "assistant",
                            "conteudo": "O titular declarou 1 conta corrente no exterior.",
                            "criada_em": "2026-12-22T13:05:03Z",
                            "request_id": "0b7e5c2d9a4f4f1e8d3c6b5a2e1f0d9c",
                            "citacoes": [
                                {"ref": "TipoItem:06-01", "label": "TipoItem", "status": "aprovado"}
                            ],
                            "confianca": 0.92,
                        },
                    ],
                    "compartilhamento": {
                        "token": TOKEN_EXEMPLO,
                        "criado_em": "2026-12-22T13:12:00Z",
                    },
                }
            ]
        }
    )

    mensagens: list[Mensagem]
    compartilhamento: Compartilhamento | None


class AtualizarConversa(BaseModel):
    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"examples": [{"titulo": "Imóvel vendido em 2025"}]}
    )

    titulo: str | None = Field(default=None, min_length=1, max_length=120)
    arquivada: bool | None = Field(default=None, description="Arquivar desfixa (ADR 0015).")
    fixada: bool | None = Field(
        default=None,
        description="Fixar no topo (ADR 0015). Vale o estado FINAL do pedido: "
        '`{"arquivada": false, "fixada": true}` desarquiva e fixa (o "Desfazer" de arquivar uma '
        'fixada); `{"arquivada": true, "fixada": true}` dá 409 `conversa_arquivada`. No máximo '
        "20 por dono (409 `limite_de_fixadas`). 501 até a #203 entrar.",
    )

    @model_validator(mode="after")
    def _algo_para_mudar(self) -> "AtualizarConversa":
        if self.titulo is None and self.arquivada is None and self.fixada is None:
            msg = "informe titulo, arquivada e/ou fixada"
            raise ValueError(msg)
        if self.titulo is not None and (not self.titulo.strip() or "\x00" in self.titulo):
            msg = "titulo inválido"
            raise ValueError(msg)
        return self


class CitacaoExportada(BaseModel):
    ref: str
    label: str
    texto: str | None
    status: Literal["aprovado", "proposto"] | None


class AfirmacaoExportada(BaseModel):
    texto: str
    citacoes: list[str] = Field(description="As refs que sustentam a frase.")


class MensagemExportada(BaseModel):
    papel: Literal["user", "assistant"]
    conteudo: str
    criada_em: datetime
    estado: Literal["pendente", "respondida", "erro", "interrompida"] | None = Field(
        description="Só na pergunta (null na resposta): a pergunta que ficou sem resposta diz "
        "por quê."
    )
    abstencao: str | None = Field(
        description="Só na resposta (null na pergunta): o motivo da abstenção, se houve."
    )
    afirmacoes: list[AfirmacaoExportada] | None = Field(
        description="Só na resposta (null na pergunta): cada frase com as suas fontes."
    )
    citacoes: list[CitacaoExportada]


class ConversaExportada(BaseModel):
    """O arquivo JSON da exportação (ADR 0015): o mesmo conteúdo da leitura da conversa, com o
    CPF pseudonimizado como foi gravado. O TXT traz o mesmo, para ser lido por gente: datas no
    horário de Brasília, sem a marcação do markdown (`**`, `|---|`), o estado da pergunta e a
    abstenção por extenso, e as fontes numeradas, cada frase com o número das suas."""

    versao: Literal["exportacao-1"]
    id: str
    titulo: str
    criada_em: datetime
    exportada_em: datetime
    mensagens: list[MensagemExportada]


class Exclusao(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"excluida_em": "2026-12-22T13:10:00Z", "desfazer_ate": "2026-12-22T13:10:30Z"}
            ]
        }
    )

    excluida_em: datetime
    desfazer_ate: datetime = Field(description="Até quando POST .../restaurar desfaz.")


def _resumo(linha: repo.ConversaLinha) -> dict[str, Any]:
    return {
        "id": linha.id,
        "titulo": linha.titulo,
        "titulo_origem": linha.titulo_origem,
        "arquivada": linha.arquivada,
        "compartilhada": linha.compartilhada,
        "fixada": False,  # a coluna entra com a #203
        "criada_em": linha.criada_em,
        "atualizada_em": linha.atualizada_em,
    }


def _mensagem(linha: dict[str, Any]) -> Mensagem:
    """A mensagem do assistant guarda o AnswerResult do done; a interface lê dele os campos."""
    campos = {
        chave: linha.get(chave)
        for chave in ("id", "turno_id", "papel", "conteudo", "criada_em", "request_id")
    }
    if linha.get("papel") == "user":
        campos |= {"estado": linha.get("estado"), "erro_codigo": linha.get("erro_codigo")}
    if (resultado := linha.get("resultado")) is not None:
        campos |= {
            "afirmacoes": resultado.get("claims", []),
            "citacoes": resultado.get("citations", []),
            # O detalhe legado com a classe do erro sai neutro, como no stream (#162).
            "verificacao": [
                passo_publico(VerificationStep.model_validate(p))
                for p in resultado.get("verification", [])
            ],
            "confianca": resultado.get("confidence"),
            "abstencao": resultado.get("abstention_reason"),
            "tabelas": resultado.get("tables", []),
        }
    return Mensagem.model_validate(campos)


def _limpo(texto: str, settings: Settings) -> str:
    """Como veio, só com o CPF trocado pela mesma regra da conversa gravada (#254 e #265)."""
    return pseudonimizar_preservando(texto.replace("\x00", ""), settings.pseudonimo_key).strip()


def _termo(texto: str, settings: Settings) -> str:
    """O termo da busca: o CPF trocado como na gravação e, depois, NFKC, a mesma forma em que o
    banco compara o texto gravado (#265)."""
    return unicodedata.normalize("NFKC", _limpo(texto, settings)).strip()


@router.get(
    "/conversas",
    summary="Listar conversas",
    description="Com a #203 (ADR 0015): as fixadas primeiro, em ordem alfabética do título (sem "
    "acento e sem caixa, desempate pelo id), todas na primeira página e FORA do `limite`; "
    "as páginas seguintes têm só as não fixadas, por `atualizada_em`, pelo cursor. Com `q`, "
    "as fixadas que casam também vêm na frente, na mesma ordem.",
)
async def listar(
    sessao: Dono,
    db: Annotated[AsyncEngine, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    arquivadas: bool = False,
    q: Annotated[str | None, Query(max_length=200, description="Título ou conteúdo.")] = None,
    limite: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> ListaConversas:
    try:
        posicao = repo.Cursor.decodificar(cursor) if cursor else None
    except ValueError:
        raise ApiError(422, "cursor_invalido", "Cursor inválido.") from None
    # Um CPF digitado na busca vira o pseudônimo, que é o que está gravado.
    termo = _termo(q, settings) if q else None
    itens, proximo = await repo.listar(
        db,
        dono_id=sessao.conta_id,
        arquivadas=arquivadas,
        termo=termo or None,
        limite=limite,
        cursor=posicao,
    )
    return ListaConversas(
        itens=[ConversaItem(**_resumo(i), trecho=i.trecho) for i in itens],
        proximo_cursor=proximo.codificar() if proximo else None,
    )


@router.get(
    "/conversas/{conversa_id}", summary="Conversa com as mensagens", responses=NAO_ENCONTRADA
)
async def obter(
    conversa_id: ConversaId, sessao: Dono, db: Annotated[AsyncEngine, Depends(get_db)]
) -> ConversaDetalhe:
    completa = await repo.obter(db, conversa_id, dono_id=sessao.conta_id)
    if completa is None:
        raise _nao_encontrada()
    return ConversaDetalhe(
        **_resumo(completa.conversa),
        mensagens=[_mensagem(m) for m in completa.mensagens],
        compartilhamento=(
            Compartilhamento(**completa.compartilhamento) if completa.compartilhamento else None
        ),
    )


@router.patch(
    "/conversas/{conversa_id}",
    summary="Renomear, arquivar e/ou fixar",
    dependencies=[Depends(exigir_sessao_com_csrf)],
    responses={
        **RESPOSTAS_MUTACAO,
        **NAO_ENCONTRADA,
        409: {"model": ErrorResponse, "description": "limite_de_fixadas ou conversa_arquivada."},
        **REQUISICAO_INVALIDA,
        **NAO_IMPLEMENTADO,
    },
)
async def atualizar(
    conversa_id: ConversaId,
    body: AtualizarConversa,
    sessao: Dono,
    db: Annotated[AsyncEngine, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ConversaResumo:
    if body.fixada is not None:
        raise nao_implementado(203)
    titulo = _limpo(body.titulo, settings) if body.titulo is not None else None
    linha = await repo.atualizar(
        db, conversa_id, dono_id=sessao.conta_id, titulo=titulo, arquivada=body.arquivada
    )
    if linha is None:
        raise _nao_encontrada()
    return ConversaResumo(**_resumo(linha))


@router.get(
    "/conversas/{conversa_id}/exportacao",
    summary="Exportar a conversa em TXT ou JSON (arquivo para baixar)",
    response_class=Response,
    responses={
        200: {
            "model": ConversaExportada,
            "description": "O arquivo, com `Content-Disposition: attachment` e o nome "
            "`conversa-<id>.txt` ou `conversa-<id>.json`.",
            "content": {"text/plain": {"schema": {"type": "string"}}},
        },
        **NAO_ENCONTRADA,
        **REQUISICAO_INVALIDA,
        **NAO_IMPLEMENTADO,
    },
)
async def exportar(
    conversa_id: ConversaId,
    formato: Annotated[Literal["txt", "json"], Query(description="txt ou json.")],
) -> Response:
    """Só a conversa do próprio dono; a de outro dono responde 404 (ADR 0015)."""
    del conversa_id, formato
    raise nao_implementado(203)


@router.delete(
    "/conversas/{conversa_id}",
    summary="Excluir (com desfazer)",
    dependencies=[Depends(exigir_sessao_com_csrf)],
    responses={**RESPOSTAS_MUTACAO, **NAO_ENCONTRADA},
)
async def excluir(
    conversa_id: ConversaId, sessao: Dono, db: Annotated[AsyncEngine, Depends(get_db)]
) -> Exclusao:
    excluida_em = await repo.excluir(db, conversa_id, dono_id=sessao.conta_id)
    if excluida_em is None:
        raise _nao_encontrada()
    return Exclusao(
        excluida_em=excluida_em, desfazer_ate=excluida_em + timedelta(seconds=repo.DESFAZER_S)
    )


@router.post(
    "/conversas/{conversa_id}/restaurar",
    summary="Desfazer a exclusão",
    dependencies=[Depends(exigir_sessao_com_csrf)],
    responses={**RESPOSTAS_MUTACAO, **NAO_ENCONTRADA},
)
async def restaurar(
    conversa_id: ConversaId, sessao: Dono, db: Annotated[AsyncEngine, Depends(get_db)]
) -> ConversaResumo:
    """Com a #203 (ADR 0015): a conversa fixada volta fixada, ou sem fixar se o dono já tem 20
    fixadas; restaurar nunca falha por isso."""
    linha = await repo.restaurar(db, conversa_id, dono_id=sessao.conta_id)
    if linha is None:
        raise _nao_encontrada()
    return ConversaResumo(**_resumo(linha))


class LinkCompartilhado(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "token": TOKEN_EXEMPLO,
                    "criado_em": "2026-12-22T13:12:00Z",
                }
            ]
        }
    )

    token: str = Field(description="Vai na URL pública que o web monta (/c/{token}).")
    criado_em: datetime


@router.post(
    "/conversas/{conversa_id}/compartilhar",
    summary="Criar (ou obter) o link público somente leitura",
    dependencies=[Depends(exigir_sessao_com_csrf)],
    responses={**RESPOSTAS_MUTACAO, **NAO_ENCONTRADA},
)
async def compartilhar(
    conversa_id: ConversaId, sessao: Dono, db: Annotated[AsyncEngine, Depends(get_db)]
) -> LinkCompartilhado:
    """Um link ativo por conversa; repetir devolve o mesmo. O conteúdo fica congelado no
    momento do compartilhar: para atualizar, revogar e compartilhar de novo."""
    link = await repo.compartilhar(db, conversa_id, snapshot_publico, dono_id=sessao.conta_id)
    if link is None:
        raise _nao_encontrada()
    return LinkCompartilhado(token=link.token, criado_em=link.criado_em)


@router.delete(
    "/conversas/{conversa_id}/compartilhar",
    status_code=204,
    summary="Revogar o link público",
    dependencies=[Depends(exigir_sessao_com_csrf)],
    responses={**RESPOSTAS_MUTACAO, **NAO_ENCONTRADA},
)
async def revogar(
    conversa_id: ConversaId, sessao: Dono, db: Annotated[AsyncEngine, Depends(get_db)]
) -> None:
    if not await repo.revogar(db, conversa_id, dono_id=sessao.conta_id):
        raise _nao_encontrada()
