"""`POST /v1/documents`: contrato de ingestão do n8n (#5). Ver `docs/contrato-ingestao.md`.

Um registro por documento: texto por página (com a confiança do OCR), origem, hash SHA-256
do arquivo original e metadados livres. Idempotente pelo hash: o primeiro envio responde 202
com o id; o reenvio, 200 com o mesmo id. Autenticação por token de serviço (`INGEST_TOKEN`),
não pela sessão do usuário: é a única rota /v1 com esse esquema.
"""

import hmac
import json
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.api.deps import get_app_settings, get_db, get_graph
from irpf_ai.api.errors import ApiError, ErrorResponse
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import (
    CPF_MASK,
    cpf_valido,
    id_opaco,
    parece_documento,
    pseudonimizar_cpf,
    pseudonimizar_documento,
)
from irpf_ai.db.documentos import (
    DocumentoEmOutroDossieError,
    NovoDocumento,
    Pagina,
    descartar,
    descartar_reserva_incompativel,
    liberar_para_extracao,
    registrar,
)
from irpf_ai.db.sanitizacao import sanitizar_json
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.documentos import dossies_do_documento, integrar_documento

log = get_logger(__name__)

MAX_PAGINAS_SCHEMA = 5000  # teto do schema; o do ambiente é INGEST_MAX_PAGINAS
MAX_TEXTO_PAGINA = 200_000
MAX_METADADOS_BYTES = 32 * 1024
PREFIXO_SINTETICO = "SINT-"  # dossiês sintéticos (ADR 0003) nunca recebem documento real

ESQUEMA_INGESTAO = HTTPBearer(
    scheme_name="ingestao",
    description="Authorization: Bearer <INGEST_TOKEN do ambiente> (token de serviço do n8n).",
    auto_error=False,
)

RESPOSTAS: dict[int | str, dict[str, Any]] = {
    200: {"description": "Reenvio: o documento já existia (mesmo hash); devolve o mesmo id."},
    401: {"model": ErrorResponse, "description": "token_invalido: token ausente ou errado."},
    409: {
        "model": ErrorResponse,
        "description": "documento_em_outro_dossie: o mesmo arquivo já veio para outro dossiê.",
    },
    503: {
        "model": ErrorResponse,
        "description": (
            "ingestao_indisponivel: INGEST_TOKEN não configurado no ambiente. "
            "grafo_indisponivel: o Neo4j não respondeu, antes de gravar (nada gravado) ou "
            "depois (texto gravado, ainda fora da fila de extração); reenvie o mesmo documento "
            "(o reenvio é seguro e devolve o mesmo id)."
        ),
    },
}


async def exigir_token_ingestao(
    settings: Annotated[Settings, Depends(get_app_settings)],
    credenciais: Annotated[HTTPAuthorizationCredentials | None, Security(ESQUEMA_INGESTAO)] = None,
) -> None:
    esperado = settings.ingest_token
    if esperado is None:
        raise ApiError(503, "ingestao_indisponivel", "Ingestão não configurada neste ambiente.")
    enviado = credenciais.credentials if credenciais is not None else ""
    if not hmac.compare_digest(enviado.encode(), esperado.get_secret_value().encode()):
        log.warning("ingestao_token_recusado")
        raise ApiError(
            401,
            "token_invalido",
            "Token de ingestão ausente ou inválido.",
            headers={"WWW-Authenticate": "Bearer"},
        )


router = APIRouter(
    prefix="/v1",
    tags=["ingestao"],
    dependencies=[Depends(exigir_token_ingestao)],
    responses={401: RESPOSTAS[401], 503: RESPOSTAS[503]},
)


def cpfs_numericos(valor: Any, chave: SecretStr | None, *, campo_cpf: bool = False) -> Any:
    """CPF que chegou como NÚMERO nos metadados (planilha: `52998224725` ou `52998224725.0`)
    vira o mesmo token `<cpf:...>` do texto.

    - Em campo cujo nome tem "cpf" (inclusive em listas e objetos dentro dele), todo número
      inteiro de até 11 dígitos é completado com zeros à esquerda (o CPF `000.xxx.xxx-xx` vira
      um número de 8 dígitos na planilha): com DV válido vira o token; sem, `<cpf>` (é um CPF
      mal digitado, e não sai em claro).
    - Fora deles, só números de 9 a 11 dígitos com DV válido: medidas comuns ficam.
    """
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, int) or (isinstance(valor, float) and valor.is_integer()):
        numero = int(valor)
        if not 0 <= numero < 10**11:
            return valor
        digitos = f"{numero:011d}"
        if cpf_valido(digitos) and (campo_cpf or numero >= 10**8):
            return f"<cpf:{pseudonimizar_cpf(digitos, chave)}>"
        return CPF_MASK if campo_cpf else valor
    if isinstance(valor, dict):
        return {
            k: cpfs_numericos(v, chave, campo_cpf=campo_cpf or "cpf" in k.casefold())
            for k, v in valor.items()
        }
    if isinstance(valor, list):
        return [cpfs_numericos(v, chave, campo_cpf=campo_cpf) for v in valor]
    return valor


def _em_outro_dossie() -> ApiError:
    return ApiError(
        409, "documento_em_outro_dossie", "Este arquivo já foi recebido para outro dossiê."
    )


def _grafo_indisponivel() -> ApiError:
    return ApiError(
        503,
        "grafo_indisponivel",
        "O grafo não respondeu. Reenvie o mesmo documento (o reenvio é seguro).",
        headers={"Retry-After": "30"},
    )


class PaginaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numero: int = Field(ge=1, le=100_000, description="Número da página, a partir de 1.")
    texto: str = Field(max_length=MAX_TEXTO_PAGINA, description="Texto da página (OCR ou nativo).")
    confianca_ocr: float | None = Field(
        default=None,
        ge=0,
        le=1,
        allow_inf_nan=False,
        description="Confiança do OCR de 0 a 1; nulo quando o texto é nativo do arquivo.",
    )


class DocumentoIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "dossie_id": "CT-042",
                    "origem": "drive/CT-042/2025/informe_rendimentos_banco.pdf",
                    "hash_sha256": "9f2c4e" + "0" * 58,
                    "mime": "application/pdf",
                    "ano_calendario": 2025,
                    "paginas": [
                        {"numero": 1, "texto": "Informe de rendimentos ...", "confianca_ocr": 0.97},
                        {
                            "numero": 2,
                            "texto": "Rendimentos tributáveis ...",
                            "confianca_ocr": 0.95,
                        },
                    ],
                    "metadados": {"pasta": "2025", "remetente": "n8n"},
                }
            ]
        },
    )

    dossie_id: str = Field(
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$",
        description="Id do dossiê (contribuinte) no escritório. Nunca um CPF.",
    )
    origem: str = Field(min_length=1, max_length=1024, description="Caminho ou nome do arquivo.")
    hash_sha256: str = Field(
        pattern=r"^[0-9a-fA-F]{64}$",
        description="SHA-256 do arquivo original (chave de idempotência).",
    )
    mime: str = Field(max_length=127, pattern=r"^[\w.+-]+/[\w.+-]+$", examples=["application/pdf"])
    ano_calendario: int | None = Field(default=None, ge=2000, le=2100)
    paginas: list[PaginaIn] = Field(min_length=1, max_length=MAX_PAGINAS_SCHEMA)
    metadados: dict[str, Any] = Field(
        default_factory=dict, description=f"Livres, até {MAX_METADADOS_BYTES // 1024} KiB em JSON."
    )

    @field_validator("dossie_id")
    @classmethod
    def _dossie_valido(cls, valor: str) -> str:
        if parece_documento(valor):
            msg = "dossie_id não pode conter CPF, CNPJ ou 11+ dígitos seguidos"
            raise ValueError(msg)
        if valor.upper().startswith(PREFIXO_SINTETICO):
            msg = f"dossie_id com prefixo {PREFIXO_SINTETICO} é reservado aos dossiês sintéticos"
            raise ValueError(msg)
        return valor

    @field_validator("hash_sha256")
    @classmethod
    def _hash_minusculo(cls, valor: str) -> str:
        return valor.lower()

    @field_validator("metadados")
    @classmethod
    def _metadados_pequenos(cls, valor: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(valor, ensure_ascii=False).encode()) > MAX_METADADOS_BYTES:
            msg = f"metadados acima de {MAX_METADADOS_BYTES // 1024} KiB"
            raise ValueError(msg)
        return valor

    @model_validator(mode="after")
    def _paginas_unicas(self) -> "DocumentoIn":
        numeros = [p.numero for p in self.paginas]
        if len(set(numeros)) != len(numeros):
            msg = "número de página repetido"
            raise ValueError(msg)
        return self


class DocumentoRecebido(BaseModel):
    id: str
    hash_sha256: str
    dossie_id: str
    paginas: int
    status: Literal["recebido", "existente"] = Field(
        description="recebido (202, primeiro envio) ou existente (200, reenvio do mesmo hash)."
    )


@router.post(
    "/documents",
    status_code=202,
    summary="Recebe um documento do n8n (texto por página)",
    responses={k: v for k, v in RESPOSTAS.items() if k in (200, 409)},
)
async def receber_documento(
    body: DocumentoIn,
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    db: Annotated[AsyncEngine, Depends(get_db)],
    graph: Annotated[GraphClient, Depends(get_graph)],
) -> DocumentoRecebido:
    inicio = time.perf_counter()
    if len(body.paginas) > settings.ingest_max_paginas:
        raise ApiError(
            422, "paginas_demais", f"Mais de {settings.ingest_max_paginas} páginas por documento."
        )
    chave = settings.pseudonimo_key

    def sanitize(texto: str) -> str:
        return pseudonimizar_documento(texto, chave)

    # CPF pseudonimizado e U+0000 removido ANTES de qualquer gravação (texto, origem e
    # metadados, inclusive as chaves). O texto fora dos CPFs fica como veio (nº, m²).
    novo = NovoDocumento(
        id=id_opaco(),
        hash_sha256=body.hash_sha256,
        dossie_id=body.dossie_id,
        origem=sanitizar_json(body.origem, sanitize),
        mime=body.mime,
        ano_calendario=body.ano_calendario,
        metadados=sanitizar_json(cpfs_numericos(body.metadados, chave), sanitize),
        paginas=[
            Pagina(p.numero, sanitizar_json(p.texto, sanitize), p.confianca_ocr)
            for p in sorted(body.paginas, key=lambda p: p.numero)
        ],
    )
    # Titularidade no grafo ANTES de gravar: a carga do #80 também liga Documento a Dossie,
    # sem linha no Postgres. Documento de outro dossiê: 409, sem linha, pendência nem vínculo.
    try:
        dossies = await dossies_do_documento(graph, body.hash_sha256)
    except Exception as exc:
        log.error("documento_grafo_falhou", etapa="conferencia", exc_info=exc)
        raise _grafo_indisponivel() from None
    if len(set(dossies)) == 1:
        # O grafo tem um dono só: uma reserva provisória (aguardando_grafo) de OUTRO dossiê
        # para este hash nunca vai se confirmar e prenderia o arquivo. Ela sai; extrações já
        # liberadas e páginas de um dossiê nunca vão para outro.
        await descartar_reserva_incompativel(db, body.hash_sha256, dono=dossies[0])
    if any(dossie != body.dossie_id for dossie in dossies):
        raise _em_outro_dossie()
    try:
        registro = await registrar(db, novo)
    except DocumentoEmOutroDossieError:
        raise _em_outro_dossie() from None
    try:
        # Também no reenvio: refaz a escrita (MERGE) se o Neo4j tinha falhado da outra vez.
        integrado = await integrar_documento(
            graph,
            id=registro.id,
            hash_sha256=body.hash_sha256,
            dossie_id=body.dossie_id,
            mime=registro.mime,
            paginas=registro.total_paginas,
            ano_calendario=registro.ano_calendario,
        )
    except Exception as exc:
        log.error("documento_grafo_falhou", etapa="escrita", documento_id=registro.id, exc_info=exc)
        raise _grafo_indisponivel() from None
    if not integrado:
        # Outro dossiê ganhou o documento entre a conferência e a escrita: nada fica.
        if registro.novo:
            await descartar(db, registro.id)
        raise _em_outro_dossie()
    # Só agora o Extrator (#91) o vê; reenvio de extração já feita não volta à fila.
    await liberar_para_extracao(db, registro.id)
    log.info(
        "documento_recebido",
        documento_id=registro.id,
        dossie_id=body.dossie_id,
        paginas=registro.total_paginas,
        novo=registro.novo,
        latency_ms=round((time.perf_counter() - inicio) * 1000, 2),
    )
    if not registro.novo:
        response.status_code = 200
    return DocumentoRecebido(
        id=registro.id,
        hash_sha256=body.hash_sha256,
        dossie_id=body.dossie_id,
        paginas=registro.total_paginas,
        status="recebido" if registro.novo else "existente",
    )
