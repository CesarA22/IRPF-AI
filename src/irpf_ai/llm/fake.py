"""Gateway falso e determinístico para testes. Nunca chama a rede.

```python
fake = FakeLLMGateway({"agente.roteador": RouteDecision(rotas=["ferramenta"])})
fake = FakeLLMGateway({"agente.gerador": lambda call: {"claims": [...]}})
fake = FakeLLMGateway({"agente.juiz": LLMTimeoutError("simulado")})  # testa o caminho de erro
```

- A resposta é escolhida pelo `prompt.id`. Pode ser instância do schema, dict (validado contra o
  schema), exceção (levantada) ou callable que recebe a `FakeCall` e devolve um dos anteriores.
- Prompt sem resposta registrada levanta `LLMConfigError`: teste não passa calado.
- O prompt é renderizado de verdade, então variável faltando ou sobrando quebra o teste.
- `embed` devolve um vetor unitário derivado do hash do texto (mesmo texto, mesmo vetor), na
  dimensão pedida. `vectors` permite fixar vetores de textos específicos.
- Toda chamada fica em `calls`, e o consumo (custo zero) entra no `track_usage()`.
"""

import hashlib
import math
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel

from irpf_ai.llm.cache import CachePolicy
from irpf_ai.llm.errors import LLMConfigError
from irpf_ai.llm.prompts import PromptRef, RenderedPrompt
from irpf_ai.llm.types import (
    CallKind,
    EmbeddingResult,
    ImageInput,
    ReasoningEffort,
    StructuredResult,
    Tier,
    Usage,
)
from irpf_ai.llm.usage import record_usage

FAKE_MODEL = "fake"


@dataclass(frozen=True, slots=True)
class FakeCall:
    kind: CallKind
    prompt_id: str | None = None
    prompt_version: str | None = None
    variables: Mapping[str, object] = field(default_factory=dict)
    rendered: RenderedPrompt | None = None
    schema: type[BaseModel] | None = None
    tier: Tier | None = None
    images: tuple[ImageInput, ...] = ()
    texts: tuple[str, ...] = ()
    cache: bool | CachePolicy = True
    max_output_tokens: int | None = None
    timeout_s: float | None = None
    reasoning_effort: ReasoningEffort | None = None
    temperature: float | None = None


type FakeValue = BaseModel | Mapping[str, object] | Exception
type FakeResponse = FakeValue | Callable[[FakeCall], FakeValue]


class FakeLLMGateway:
    def __init__(
        self,
        responses: Mapping[str, FakeResponse] | None = None,
        *,
        embedding_dimensions: int = 1536,
        vectors: Mapping[str, Sequence[float]] | None = None,
    ) -> None:
        self.responses: dict[str, FakeResponse] = dict(responses or {})
        self.embedding_dimensions = embedding_dimensions
        self.vectors = {text: list(vector) for text, vector in (vectors or {}).items()}
        self.calls: list[FakeCall] = []
        self.closed = False

    async def generate_structured[T: BaseModel](
        self,
        *,
        prompt: PromptRef,
        variables: Mapping[str, object],
        schema: type[T],
        tier: Tier,
        cache: bool | CachePolicy = True,
        max_output_tokens: int | None = None,
        timeout_s: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        temperature: float | None = None,
    ) -> StructuredResult[T]:
        call = FakeCall(
            kind="structured",
            prompt_id=prompt.id,
            prompt_version=prompt.version,
            variables=dict(variables),
            rendered=prompt.render(variables),
            schema=schema,
            tier=tier,
            cache=cache,
            max_output_tokens=max_output_tokens,
            timeout_s=timeout_s,
            reasoning_effort=reasoning_effort,
            temperature=temperature,
        )
        return self._answer(call, prompt, schema)

    async def vision[T: BaseModel](
        self,
        *,
        prompt: PromptRef,
        variables: Mapping[str, object],
        images: Sequence[ImageInput],
        schema: type[T],
        cache: bool = True,
        max_output_tokens: int | None = None,
        timeout_s: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> StructuredResult[T]:
        if not images:
            msg = "vision precisa de ao menos uma imagem"
            raise ValueError(msg)
        call = FakeCall(
            kind="vision",
            prompt_id=prompt.id,
            prompt_version=prompt.version,
            variables=dict(variables),
            rendered=prompt.render(variables),
            schema=schema,
            images=tuple(images),
            cache=cache,
            max_output_tokens=max_output_tokens,
            timeout_s=timeout_s,
            reasoning_effort=reasoning_effort,
        )
        return self._answer(call, prompt, schema)

    async def embed(
        self, texts: Sequence[str], *, cache: bool = True, timeout_s: float | None = None
    ) -> EmbeddingResult:
        if any(not text.strip() for text in texts):
            msg = "texto vazio não tem embedding"
            raise ValueError(msg)
        self.calls.append(
            FakeCall(kind="embedding", texts=tuple(texts), cache=cache, timeout_s=timeout_s)
        )
        vectors = [self._vector(text) for text in texts]
        usage = Usage(
            kind="embedding",
            model=FAKE_MODEL,
            input_tokens=sum(_tokens(text) for text in texts),
            cost_usd=0.0,
        )
        record_usage(usage)
        return EmbeddingResult(
            vectors=vectors, model=FAKE_MODEL, dimensions=self.embedding_dimensions, usage=usage
        )

    async def aclose(self) -> None:
        self.closed = True

    def calls_for(self, prompt_id: str) -> list[FakeCall]:
        return [call for call in self.calls if call.prompt_id == prompt_id]

    def _answer[T: BaseModel](
        self, call: FakeCall, prompt: PromptRef, schema: type[T]
    ) -> StructuredResult[T]:
        self.calls.append(call)
        if prompt.id not in self.responses:
            msg = f"FakeLLMGateway: sem resposta registrada para {prompt.id!r}"
            raise LLMConfigError(msg)
        response = self.responses[prompt.id]
        value: FakeValue = response(call) if callable(response) else response
        if isinstance(value, Exception):
            raise value
        if isinstance(value, schema):
            parsed = value
        elif isinstance(value, BaseModel):
            parsed = schema.model_validate(value.model_dump())
        else:
            parsed = schema.model_validate(dict(value))
        rendered = call.rendered
        usage = Usage(
            kind=call.kind,
            model=FAKE_MODEL,
            prompt_id=prompt.id,
            prompt_version=prompt.version,
            input_tokens=_tokens(rendered.system + rendered.user) if rendered else 0,
            output_tokens=_tokens(parsed.model_dump_json()),
            cost_usd=0.0,
        )
        record_usage(usage)
        return StructuredResult(value=parsed, usage=usage)

    def _vector(self, text: str) -> list[float]:
        if text in self.vectors:
            return list(self.vectors[text])
        dims = self.embedding_dimensions
        raw = hashlib.shake_256(text.encode()).digest(4 * dims)
        values = [x / 2**31 - 1.0 for x in struct.unpack(f"<{dims}I", raw)]
        norm = math.sqrt(sum(v * v for v in values)) or 1.0
        return [v / norm for v in values]


def _tokens(text: str) -> int:
    """Estimativa determinística (~4 caracteres por token)."""
    return max(1, len(text) // 4)
