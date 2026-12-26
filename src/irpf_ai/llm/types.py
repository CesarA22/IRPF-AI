"""Tipos públicos do gateway LLM."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Tier = Literal["fast", "strong"]
"""Nível do modelo de texto: `fast` = OPENAI_MODEL_FAST, `strong` = OPENAI_MODEL_STRONG."""

CallKind = Literal["structured", "vision", "embedding"]
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high"]
"""Esforço de raciocínio do modelo. Baixo ou `none` para roteador e juiz (latência)."""
ImageMime = Literal["image/png", "image/jpeg", "image/webp", "image/gif"]
ImageDetail = Literal["low", "high", "auto"]


class Usage(BaseModel):
    """Consumo de UMA chamada ao gateway. Sem conteúdo: pode ir para log e auditoria.

    Em acerto de cache (`cached=True`) não houve chamada ao provedor: tokens e custo são zero.
    `cost_usd` é None quando o modelo não está em `LLM_PRICES`. Chamada que falhou também gera
    um `Usage`, com o consumo já pago (ex.: recusa, saída fora do schema, lotes concluídos) e
    `error` com o nome da classe do erro; `attempts` conta as requisições enviadas.
    """

    model_config = ConfigDict(frozen=True)

    kind: CallKind
    model: str
    prompt_id: str | None = None
    prompt_version: str | None = None
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    latency_ms: float = 0.0
    cached: bool = False
    attempts: int = Field(default=1, ge=0)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class StructuredResult[T: BaseModel]:
    """Resultado de `generate_structured` e `vision`: o objeto validado e o consumo."""

    value: T
    usage: Usage


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    """Vetores na mesma ordem dos textos de entrada.

    `usage` soma os lotes enviados ao provedor (zero se tudo veio do cache).
    """

    vectors: list[list[float]]
    model: str
    dimensions: int
    usage: Usage


@dataclass(frozen=True, slots=True)
class ImageInput:
    """Uma imagem (por exemplo, uma página digitalizada) para `vision`."""

    data: bytes
    mime: ImageMime
    detail: ImageDetail = "auto"
