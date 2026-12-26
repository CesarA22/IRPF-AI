"""`/v1/admin/usuarios`: as contas da PoC, gerenciadas pelo admin (ADR 0015, #201).

CONTRATO publicado antes da implementação: os modelos são os definitivos, a sessão, o CSRF e o
papel são conferidos como serão, e cada rota responde 501 `nao_implementado` até a #201 entrar.
A senha nunca volta em resposta, log nem auditoria.
"""

from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field, model_validator

from irpf_ai.api.errors import NAO_IMPLEMENTADO, ErrorResponse, nao_implementado
from irpf_ai.api.session import (
    RESPOSTAS_ADMIN,
    Papel,
    Sessao,
    exigir_admin,
    exigir_admin_com_csrf,
)

router = APIRouter(prefix="/v1/admin", tags=["contas"])

UsuarioId = Annotated[
    str, Path(pattern=r"^[0-9a-f]{32}$", description="Id da conta (hexadecimal de 32).")
]
_LOGIN = r"^[A-Za-z0-9._-]{3,64}$"
_SENHA = (
    "De 12 a 128 caracteres, diferente do login e da senha atual (NIST 800-63B); a que falha "
    "volta 422 `senha_fraca`."
)

USUARIO_404: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": "usuario_nao_encontrado."}
}


class Conta(BaseModel):
    """Uma conta, como o admin a vê. Sem a senha e sem o hash."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
                    "usuario": "consultor.um",
                    "nome": "Consultor Um",
                    "papel": "usuario",
                    "ativa": True,
                    "troca_de_senha_obrigatoria": True,
                    "criada_em": "2026-12-26T13:00:00Z",
                    "ultimo_acesso_em": None,
                    "senha_alterada_em": None,
                }
            ]
        }
    )

    id: str
    usuario: str = Field(description="O login, em minúsculas e único.")
    nome: str = Field(description="O nome de exibição (a saudação do web).")
    papel: Papel
    ativa: bool
    troca_de_senha_obrigatoria: bool
    criada_em: datetime
    ultimo_acesso_em: datetime | None
    senha_alterada_em: datetime | None


class NovaConta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    usuario: str = Field(pattern=_LOGIN, description="3 a 64 de a-z, 0-9, ponto, _ e -.")
    nome: str = Field(min_length=1, max_length=120)
    papel: Papel
    senha_provisoria: str = Field(min_length=1, max_length=128, description=_SENHA)


class AlteracaoDeConta(BaseModel):
    """Só o que muda. O admin não muda o próprio papel nem desativa a si mesmo (409
    `proprio_usuario`), e o sistema nunca fica sem admin ativo (409 `ultimo_admin`)."""

    model_config = ConfigDict(extra="forbid")

    nome: str | None = Field(default=None, min_length=1, max_length=120)
    papel: Papel | None = None
    ativa: bool | None = Field(default=None, description="Desativar invalida as sessões.")

    @model_validator(mode="after")
    def _algo_para_mudar(self) -> Self:
        if self.nome is None and self.papel is None and self.ativa is None:
            msg = "informe nome, papel e/ou ativa"
            raise ValueError(msg)
        return self


class RedefinicaoDeSenha(BaseModel):
    model_config = ConfigDict(extra="forbid")

    senha_provisoria: str = Field(min_length=1, max_length=128, description=_SENHA)


@router.get(
    "/usuarios",
    summary="Listar as contas (só admin)",
    responses={**RESPOSTAS_ADMIN, **NAO_IMPLEMENTADO},
)
async def listar(_sessao: Annotated[Sessao, Depends(exigir_admin)]) -> list[Conta]:
    """Todas as contas, em ordem de nome."""
    raise nao_implementado(201)


@router.post(
    "/usuarios",
    status_code=201,
    summary="Criar uma conta (só admin)",
    responses={
        **RESPOSTAS_ADMIN,
        409: {"model": ErrorResponse, "description": "usuario_existente."},
        422: {"model": ErrorResponse, "description": "senha_fraca ou requisição inválida."},
        **NAO_IMPLEMENTADO,
    },
)
async def criar(
    body: NovaConta, _sessao: Annotated[Sessao, Depends(exigir_admin_com_csrf)]
) -> Conta:
    """A conta nasce com a troca de senha obrigatória no primeiro login."""
    del body
    raise nao_implementado(201)


@router.patch(
    "/usuarios/{usuario_id}",
    summary="Alterar nome, papel ou situação de uma conta (só admin)",
    responses={
        **RESPOSTAS_ADMIN,
        **USUARIO_404,
        409: {"model": ErrorResponse, "description": "proprio_usuario ou ultimo_admin."},
        **NAO_IMPLEMENTADO,
    },
)
async def alterar(
    usuario_id: UsuarioId,
    body: AlteracaoDeConta,
    _sessao: Annotated[Sessao, Depends(exigir_admin_com_csrf)],
) -> Conta:
    del usuario_id, body
    raise nao_implementado(201)


@router.post(
    "/usuarios/{usuario_id}/senha",
    status_code=204,
    summary="Redefinir a senha de uma conta (só admin)",
    responses={
        **RESPOSTAS_ADMIN,
        **USUARIO_404,
        422: {"model": ErrorResponse, "description": "senha_fraca ou requisição inválida."},
        **NAO_IMPLEMENTADO,
    },
)
async def redefinir_senha(
    usuario_id: UsuarioId,
    body: RedefinicaoDeSenha,
    _sessao: Annotated[Sessao, Depends(exigir_admin_com_csrf)],
) -> None:
    """Grava a senha provisória, marca a troca obrigatória e invalida todas as sessões da
    conta."""
    del usuario_id, body
    raise nao_implementado(201)
