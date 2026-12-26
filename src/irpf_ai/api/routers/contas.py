"""`/v1/admin/usuarios`: as contas da PoC, gerenciadas pelo admin (ADR 0015, #201).

CONTRATO publicado antes da implementação: os modelos são os definitivos, a sessão, o CSRF e o
papel são conferidos como serão, e cada rota responde 501 `nao_implementado` até a #201 entrar.
A senha temporária é do SISTEMA (aleatória; vale até a troca ou até expirar): aparece só na resposta
que a cria e nunca volta em log, auditoria nem leitura da conta.
"""

from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic.config import JsonDict

from irpf_ai.api.errors import NAO_IMPLEMENTADO, ErrorResponse, nao_implementado
from irpf_ai.api.session import (
    REQUISICAO_INVALIDA,
    RESPOSTAS_ADMIN,
    TEMPORARIA_MINIMA,
    TEMPORARIA_VALIDADE_H,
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

USUARIO_404: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": "usuario_nao_encontrado."}
}

# Fictícios e de baixa entropia (o gitleaks lê o histórico). Sem nulos: o FastAPI tira os nulos
# do /openapi.json servido, e o exemplo deixaria de valer contra o próprio schema.
_CONTA_EXEMPLO: JsonDict = {
    "id": "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
    "usuario": "consultor.um",
    "nome": "Consultor Um",
    "papel": "usuario",
    "ativa": True,
    "troca_de_senha_obrigatoria": True,
    "criada_em": "2026-12-26T13:00:00Z",
    "ultimo_acesso_em": "2026-12-26T13:05:00Z",
    "senha_alterada_em": "2026-12-26T13:00:00Z",
    "senha_temporaria_expira_em": "2026-12-29T13:00:00Z",
}
_TEMPORARIA_EXEMPLO: JsonDict = {
    "senha_temporaria": "exemplo-de-temporaria-nao-real",
    "expira_em": "2026-12-29T13:00:00Z",
}


class Conta(BaseModel):
    """Uma conta, como o admin a vê. Sem a senha, sem o hash e sem a temporária."""

    model_config = ConfigDict(json_schema_extra={"examples": [_CONTA_EXEMPLO]})

    id: str
    usuario: str = Field(description="O login, em minúsculas e único.")
    nome: str = Field(description="O nome de exibição (a saudação do web).")
    papel: Papel
    ativa: bool
    troca_de_senha_obrigatoria: bool
    criada_em: datetime
    ultimo_acesso_em: datetime | None
    senha_alterada_em: datetime | None
    senha_temporaria_expira_em: datetime | None = Field(
        description="Até quando a senha temporária pendente vale; null se não há uma (trocada "
        "ou nunca gerada). Vencida, o login com ela dá 401 `senha_temporaria_expirada`."
    )


class SenhaTemporaria(BaseModel):
    """A senha temporária gerada pelo sistema. Aparece SÓ nesta resposta; o admin a repassa."""

    model_config = ConfigDict(json_schema_extra={"examples": [_TEMPORARIA_EXEMPLO]})

    senha_temporaria: str = Field(
        min_length=TEMPORARIA_MINIMA,
        description=f"Aleatória, com {TEMPORARIA_MINIMA} caracteres ou mais. Vale para entrar "
        "até a troca ou até `expira_em`, o que vier primeiro: a sessão aberta com ela só serve "
        "para trocar a senha, e quem fecha a aba antes entra de novo com ela. Gravada só como "
        "hash argon2id.",
    )
    expira_em: datetime = Field(description=f"{TEMPORARIA_VALIDADE_H} h depois de gerada.")


class ContaCriada(SenhaTemporaria):
    model_config = ConfigDict(
        json_schema_extra={"examples": [{"conta": _CONTA_EXEMPLO, **_TEMPORARIA_EXEMPLO}]}
    )

    conta: Conta


# Sem espaços nas pontas; vazio depois disso é 422, como o título da conversa.
Nome = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class NovaConta(BaseModel):
    """Sem senha: o sistema gera a temporária e a devolve na resposta."""

    model_config = ConfigDict(extra="forbid")

    usuario: str = Field(pattern=_LOGIN, description="3 a 64 de a-z, 0-9, ponto, _ e -.")
    nome: Nome = Field(description="Gravado sem espaços nas pontas; não pode ficar vazio.")
    papel: Papel


class AlteracaoDeConta(BaseModel):
    """Só o que muda. Mudar o papel ou desativar invalida as sessões abertas da conta. O admin
    não muda o próprio papel nem desativa a si mesmo (409 `proprio_usuario`), e o sistema nunca
    fica sem admin ativo (409 `ultimo_admin`)."""

    model_config = ConfigDict(extra="forbid")

    nome: Nome | None = Field(
        default=None, description="Gravado sem espaços nas pontas; não pode ficar vazio."
    )
    papel: Papel | None = None
    ativa: bool | None = None

    @model_validator(mode="after")
    def _algo_para_mudar(self) -> Self:
        if self.nome is None and self.papel is None and self.ativa is None:
            msg = "informe nome, papel e/ou ativa"
            raise ValueError(msg)
        return self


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
    summary="Criar uma conta, com a senha temporária gerada pelo sistema (só admin)",
    responses={
        **RESPOSTAS_ADMIN,
        409: {"model": ErrorResponse, "description": "usuario_existente."},
        **REQUISICAO_INVALIDA,
        **NAO_IMPLEMENTADO,
    },
)
async def criar(
    body: NovaConta, _sessao: Annotated[Sessao, Depends(exigir_admin_com_csrf)]
) -> ContaCriada:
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
        **REQUISICAO_INVALIDA,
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
    summary="Redefinir a senha de uma conta, com uma temporária nova (só admin)",
    responses={
        **RESPOSTAS_ADMIN,
        **USUARIO_404,
        409: {
            "model": ErrorResponse,
            "description": "proprio_usuario: a própria senha se troca por POST /v1/sessao/senha, "
            "que exige a atual.",
        },
        **REQUISICAO_INVALIDA,
        **NAO_IMPLEMENTADO,
    },
)
async def redefinir_senha(
    usuario_id: UsuarioId, _sessao: Annotated[Sessao, Depends(exigir_admin_com_csrf)]
) -> SenhaTemporaria:
    """Gera a temporária, marca a troca obrigatória e invalida todas as sessões da conta."""
    del usuario_id
    raise nao_implementado(201)
