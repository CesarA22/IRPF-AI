"""Gateway OpenAI: o único ponto do código que fala com a OpenAI.

- Responses API com structured outputs (Pydantic) para texto e visão; embeddings em lote.
- Modelo escolhido por nível (`tier`) a partir das variáveis OPENAI_MODEL_*; nada fixo no código.
- Timeout por tentativa (`LLM_TIMEOUT_S`) e, opcionalmente, prazo total da chamada (`timeout_s`).
- Retry com backoff exponencial e jitter só em erro transitório (429, 408, 409, 5xx, timeout,
  conexão). 429 por falta de cota não é transitório. O retry interno do SDK fica desligado.
- Limite de concorrência por gateway (`LLM_MAX_CONCURRENCY`).
- Cache exato (Redis) por modelo + prompt (id, versão, hash) + entrada + schema; bypass por
  chamada (`cache=False`) ou global (`LLM_CACHE_ENABLED=false`).
- Um evento de log `llm_call` por chamada, com modelo, latência, tokens e custo, sem conteúdo.
- `store=False`: a OpenAI não guarda as respostas.
"""

import asyncio
import base64
import hashlib
import json
import random
import time
from array import array
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

import openai
from openai import AsyncOpenAI, omit
from openai.types import CreateEmbeddingResponse
from openai.types.responses import (
    EasyInputMessageParam,
    ParsedResponse,
    ResponseInputMessageContentListParam,
)
from pydantic import BaseModel, ValidationError
from redis.exceptions import RedisError

from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.llm.cache import LLMCache, RedisLLMCache, cache_key
from irpf_ai.llm.errors import (
    LLMConfigError,
    LLMError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequestError,
    LLMSchemaError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from irpf_ai.llm.prompts import PromptRef, RenderedPrompt
from irpf_ai.llm.types import (
    CallKind,
    EmbeddingResult,
    ImageInput,
    StructuredResult,
    Tier,
    Usage,
)
from irpf_ai.llm.usage import estimate_cost, record_usage

log = get_logger("irpf_ai.llm")

_RETRY_AFTER_CAP_S = 30.0
_MessageContent = ResponseInputMessageContentListParam


class LLMGateway(Protocol):
    """Interface pública do gateway. Implementações: `OpenAIGateway` e `FakeLLMGateway`."""

    async def generate_structured[T: BaseModel](
        self,
        *,
        prompt: PromptRef,
        variables: Mapping[str, object],
        schema: type[T],
        tier: Tier,
        cache: bool = True,
        max_output_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> StructuredResult[T]:
        """Gera um objeto `schema` a partir do prompt renderizado com `variables`."""
        ...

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
    ) -> StructuredResult[T]:
        """Lê imagens (ex.: páginas digitalizadas) com OPENAI_MODEL_VISION e devolve `schema`."""
        ...

    async def embed(
        self, texts: Sequence[str], *, cache: bool = True, timeout_s: float | None = None
    ) -> EmbeddingResult:
        """Vetoriza em lote, na ordem de entrada, com OPENAI_EMBEDDING_DIMENSIONS dimensões."""
        ...

    async def aclose(self) -> None: ...


@dataclass(frozen=True, slots=True)
class _Failure:
    """Erro já classificado: o que levantar e se vale tentar de novo."""

    error: LLMError
    transient: bool
    retry_after: float | None = None


class OpenAIGateway:
    def __init__(
        self,
        settings: Settings,
        *,
        client: AsyncOpenAI | None = None,
        cache: LLMCache | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._settings = settings
        self._owns_client = client is None
        if client is None:
            if settings.openai_api_key is None:
                msg = "OPENAI_API_KEY não configurada"
                raise LLMConfigError(msg)
            client = AsyncOpenAI(
                api_key=settings.openai_api_key.get_secret_value(),
                max_retries=0,
                timeout=settings.llm_timeout_s,
            )
        self._client = client
        self._cache = cache if settings.llm_cache_enabled else None
        self._semaphore = asyncio.Semaphore(settings.llm_max_concurrency)
        self._sleep = sleep
        self._jitter = jitter

    async def aclose(self) -> None:
        if self._cache is not None:
            await self._cache.aclose()
        if self._owns_client:
            await self._client.close()

    # ------------------------------------------------------------------ texto e visão

    async def generate_structured[T: BaseModel](
        self,
        *,
        prompt: PromptRef,
        variables: Mapping[str, object],
        schema: type[T],
        tier: Tier,
        cache: bool = True,
        max_output_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> StructuredResult[T]:
        model = self._text_model(tier)
        rendered = prompt.render(variables)
        content: _MessageContent = [{"type": "input_text", "text": rendered.user}]
        return await self._structured(
            kind="structured",
            model=model,
            prompt=prompt,
            rendered=rendered,
            content=content,
            schema=schema,
            key_extra={},
            cache=cache,
            max_output_tokens=max_output_tokens,
            timeout_s=timeout_s,
        )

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
    ) -> StructuredResult[T]:
        if not images:
            msg = "vision precisa de ao menos uma imagem"
            raise ValueError(msg)
        model = self._require(self._settings.openai_model_vision, "OPENAI_MODEL_VISION")
        rendered = prompt.render(variables)
        content: _MessageContent = [{"type": "input_text", "text": rendered.user}]
        for image in images:
            encoded = base64.b64encode(image.data).decode("ascii")
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:{image.mime};base64,{encoded}",
                    "detail": image.detail,
                }
            )
        images_key = [[hashlib.sha256(i.data).hexdigest(), i.mime, i.detail] for i in images]
        return await self._structured(
            kind="vision",
            model=model,
            prompt=prompt,
            rendered=rendered,
            content=content,
            schema=schema,
            key_extra={"images": images_key},
            cache=cache,
            max_output_tokens=max_output_tokens,
            timeout_s=timeout_s,
        )

    async def _structured[T: BaseModel](
        self,
        *,
        kind: CallKind,
        model: str,
        prompt: PromptRef,
        rendered: RenderedPrompt,
        content: _MessageContent,
        schema: type[T],
        key_extra: Mapping[str, object],
        cache: bool,
        max_output_tokens: int | None,
        timeout_s: float | None,
    ) -> StructuredResult[T]:
        started = time.perf_counter()
        use_cache = cache and self._cache is not None
        key = cache_key(
            {
                "kind": kind,
                "model": model,
                "prompt_id": prompt.id,
                "prompt_version": prompt.version,
                "prompt_hash": prompt.content_hash,
                "system": rendered.system,
                "user": rendered.user,
                "schema": schema.model_json_schema(),
                "max_output_tokens": max_output_tokens,
                **key_extra,
            }
        )
        if use_cache:
            [raw] = await self._cache_get([key])
            hit = _decode_model(raw, schema)
            if hit is not None:
                usage = self._usage(kind, model, prompt, started, cached=True, attempts=0)
                return StructuredResult(value=hit, usage=usage)

        message: EasyInputMessageParam = {"role": "user", "content": content}

        async def call(limit_s: float) -> ParsedResponse[T]:
            raw = await self._client.responses.with_raw_response.parse(
                model=model,
                instructions=rendered.system,
                input=[message],
                text_format=schema,
                max_output_tokens=omit if max_output_tokens is None else max_output_tokens,
                store=False,
                timeout=limit_s,
            )
            # Recusa e resposta incompleta são vistas no corpo, antes de o SDK tentar
            # interpretar um JSON truncado.
            _check_finish(raw.content)
            try:
                return raw.parse()
            except (ValidationError, json.JSONDecodeError) as exc:
                msg = f"resposta fora do schema {schema.__name__}"
                raise LLMSchemaError(msg) from exc

        response, attempts = await self._with_retries(call, timeout_s=timeout_s, model=model)
        value = _parsed_value(response, schema)
        tokens = response.usage
        input_tokens = tokens.input_tokens if tokens else 0
        cached_tokens = tokens.input_tokens_details.cached_tokens if tokens else 0
        output_tokens = tokens.output_tokens if tokens else 0
        usage = self._usage(
            kind,
            model,
            prompt,
            started,
            attempts=attempts,
            input_tokens=input_tokens,
            cached_input_tokens=cached_tokens,
            output_tokens=output_tokens,
        )
        if use_cache:
            await self._cache_set({key: value.model_dump_json().encode()})
        return StructuredResult(value=value, usage=usage)

    # ------------------------------------------------------------------ embeddings

    async def embed(
        self, texts: Sequence[str], *, cache: bool = True, timeout_s: float | None = None
    ) -> EmbeddingResult:
        started = time.perf_counter()
        model = self._require(self._settings.openai_embedding_model, "OPENAI_EMBEDDING_MODEL")
        dimensions = self._settings.openai_embedding_dimensions
        if any(not text.strip() for text in texts):
            msg = "texto vazio não tem embedding"
            raise ValueError(msg)

        vectors: list[list[float] | None] = [None] * len(texts)
        keys = [
            cache_key({"kind": "embedding", "model": model, "dimensions": dimensions, "text": t})
            for t in texts
        ]
        use_cache = cache and self._cache is not None
        if use_cache and texts:
            for i, raw in enumerate(await self._cache_get(keys)):
                vectors[i] = _decode_vector(raw, dimensions)

        # Textos que faltam, sem repetição; cada um pode ocupar várias posições da entrada.
        pending: dict[str, list[int]] = {}
        for i, vector in enumerate(vectors):
            if vector is None:
                pending.setdefault(texts[i], []).append(i)
        unique = list(pending)
        size = self._settings.llm_embedding_batch_size
        batches = [unique[i : i + size] for i in range(0, len(unique), size)]

        async def run_batch(batch: list[str]) -> tuple[list[list[float]], int, int]:
            async def call(limit_s: float) -> CreateEmbeddingResponse:
                return await self._client.embeddings.create(
                    model=model, input=batch, dimensions=dimensions, timeout=limit_s
                )

            response, attempts = await self._with_retries(call, timeout_s=timeout_s, model=model)
            data = sorted(response.data, key=lambda item: item.index)
            if len(data) != len(batch) or any(len(d.embedding) != dimensions for d in data):
                msg = "embeddings com quantidade ou dimensão inesperada"
                raise LLMSchemaError(msg)
            return [_as_float32(d.embedding) for d in data], response.usage.prompt_tokens, attempts

        results = await asyncio.gather(*(run_batch(b) for b in batches))
        new_entries: dict[str, bytes] = {}
        input_tokens = 0
        attempts = 0
        for batch, (batch_vectors, batch_tokens, batch_attempts) in zip(
            batches, results, strict=True
        ):
            input_tokens += batch_tokens
            attempts += batch_attempts
            for text, vector in zip(batch, batch_vectors, strict=True):
                for i in pending[text]:
                    vectors[i] = vector
                new_entries[keys[pending[text][0]]] = _encode_vector(vector)
        if use_cache:
            await self._cache_set(new_entries)

        usage = self._usage(
            "embedding",
            model,
            None,
            started,
            cached=not batches,
            attempts=attempts,
            input_tokens=input_tokens,
        )
        final = [v for v in vectors if v is not None]
        if len(final) != len(texts):
            msg = "embeddings faltando na resposta"
            raise LLMSchemaError(msg)
        return EmbeddingResult(vectors=final, model=model, dimensions=dimensions, usage=usage)

    # ------------------------------------------------------------------ infraestrutura

    def _text_model(self, tier: Tier) -> str:
        if tier == "fast":
            return self._require(self._settings.openai_model_fast, "OPENAI_MODEL_FAST")
        return self._require(self._settings.openai_model_strong, "OPENAI_MODEL_STRONG")

    @staticmethod
    def _require(value: str | None, name: str) -> str:
        if not value:
            msg = f"{name} não configurado"
            raise LLMConfigError(msg)
        return value

    async def _with_retries[R](
        self,
        call: Callable[[float], Awaitable[R]],
        *,
        timeout_s: float | None,
        model: str,
    ) -> tuple[R, int]:
        """Executa `call(limite_s)` com retry em erro transitório.

        `timeout_s` é o prazo total (tentativas + esperas); sem ele, só vale o timeout por
        tentativa (`LLM_TIMEOUT_S`).
        """
        per_attempt = self._settings.llm_timeout_s
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        attempt = 0
        while True:
            attempt += 1
            timeout = per_attempt
            if deadline is not None:
                timeout = min(per_attempt, deadline - time.monotonic())
                if timeout <= 0:
                    msg = "prazo da chamada esgotado"
                    raise LLMTimeoutError(msg)
            try:
                async with self._semaphore:
                    return await call(timeout), attempt
            except openai.OpenAIError as exc:
                failure = _classify(exc)
                delay = self._retry_delay(failure, attempt, deadline)
                if delay is None:
                    raise failure.error from exc
            log.warning(
                "llm_retry",
                model=model,
                attempt=attempt,
                error_type=type(failure.error).__name__,
                delay_s=round(delay, 3),
            )
            await self._sleep(delay)

    def _retry_delay(self, failure: _Failure, attempt: int, deadline: float | None) -> float | None:
        """Espera antes da próxima tentativa, ou None se não vale (ou não cabe) tentar de novo."""
        if not failure.transient or attempt > self._settings.llm_max_retries:
            return None
        delay = failure.retry_after
        if delay is None:
            base = self._settings.llm_retry_base_s * 2 ** (attempt - 1)
            delay = min(self._settings.llm_retry_max_s, base) * (0.5 + 0.5 * self._jitter())
        if deadline is not None and time.monotonic() + delay >= deadline:
            return None
        return delay

    def _usage(
        self,
        kind: CallKind,
        model: str,
        prompt: PromptRef | None,
        started: float,
        *,
        cached: bool = False,
        attempts: int = 1,
        input_tokens: int = 0,
        cached_input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> Usage:
        cost = (
            0.0
            if cached
            else estimate_cost(
                self._settings.llm_prices,
                model,
                input_tokens=input_tokens,
                cached_input_tokens=cached_input_tokens,
                output_tokens=output_tokens,
            )
        )
        usage = Usage(
            kind=kind,
            model=model,
            prompt_id=prompt.id if prompt else None,
            prompt_version=prompt.version if prompt else None,
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            cached=cached,
            attempts=attempts,
        )
        record_usage(usage)
        log.info("llm_call", **usage.model_dump(exclude_none=True))
        return usage

    async def _cache_get(self, keys: Sequence[str]) -> list[bytes | None]:
        if self._cache is None:
            return [None] * len(keys)
        try:
            return await self._cache.get_many(keys)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("llm_cache_indisponivel", op="get", error_type=type(exc).__name__)
            return [None] * len(keys)

    async def _cache_set(self, items: Mapping[str, bytes]) -> None:
        if self._cache is None or not items:
            return
        try:
            await self._cache.set_many(items, self._settings.llm_cache_ttl_s)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("llm_cache_indisponivel", op="set", error_type=type(exc).__name__)


def get_gateway(settings: Settings, *, cache: LLMCache | None = None) -> OpenAIGateway:
    """Gateway real. Sem `cache`, abre um cliente Redis próprio em REDIS_URL (se o cache estiver
    ligado). Na API, passe `RedisLLMCache(pool_compartilhado)`. Feche com `aclose()`."""
    if cache is None and settings.llm_cache_enabled:
        cache = RedisLLMCache.from_url(settings.redis_url.get_secret_value())
    return OpenAIGateway(settings, cache=cache)


# ---------------------------------------------------------------------- auxiliares


def _classify(exc: openai.OpenAIError) -> _Failure:
    if isinstance(exc, openai.APITimeoutError):
        return _Failure(LLMTimeoutError("timeout do provedor"), transient=True, retry_after=None)
    if isinstance(exc, openai.APIConnectionError):
        error: LLMError = LLMUnavailableError("falha de conexão com o provedor")
        return _Failure(error, transient=True, retry_after=None)
    if isinstance(exc, openai.APIStatusError):
        status = exc.status_code
        if status == 429:
            if exc.code == "insufficient_quota":
                error = LLMRateLimitError("cota do provedor esgotada")
                return _Failure(error, transient=False, retry_after=None)
            error = LLMRateLimitError("limite de taxa do provedor (HTTP 429)")
            return _Failure(error, transient=True, retry_after=_retry_after(exc))
        if status == 408:
            return _Failure(LLMTimeoutError("HTTP 408"), transient=True, retry_after=None)
        if status == 409 or status >= 500:
            error = LLMUnavailableError(f"provedor indisponível (HTTP {status})")
            return _Failure(error, transient=True, retry_after=_retry_after(exc))
        error = LLMRequestError(f"provedor recusou a requisição (HTTP {status})")
        return _Failure(error, transient=False, retry_after=None)
    return _Failure(
        LLMRequestError(f"erro do SDK: {type(exc).__name__}"), transient=False, retry_after=None
    )


def _retry_after(exc: openai.APIStatusError) -> float | None:
    headers = exc.response.headers
    for name, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        raw = headers.get(name)
        if raw is None:
            continue
        try:
            seconds = float(raw) * scale
        except ValueError:
            continue
        if 0 <= seconds <= _RETRY_AFTER_CAP_S:
            return seconds
    return None


def _check_finish(content: bytes) -> None:
    try:
        body = json.loads(content)
    except json.JSONDecodeError as exc:
        msg = "corpo de resposta inválido"
        raise LLMSchemaError(msg) from exc
    for item in body.get("output") or []:
        if item.get("type") != "message":
            continue
        if any(part.get("type") == "refusal" for part in item.get("content") or []):
            msg = "o modelo recusou responder"
            raise LLMRefusalError(msg)
    if body.get("status") == "incomplete":
        reason = (body.get("incomplete_details") or {}).get("reason")
        if reason == "content_filter":
            msg = "resposta bloqueada pelo filtro de conteúdo"
            raise LLMRefusalError(msg)
        msg = f"resposta incompleta ({reason})"
        raise LLMSchemaError(msg)


def _parsed_value[T: BaseModel](response: ParsedResponse[T], schema: type[T]) -> T:
    value = response.output_parsed
    if not isinstance(value, schema):
        msg = f"resposta sem objeto {schema.__name__}"
        raise LLMSchemaError(msg)
    return value


def _decode_model[T: BaseModel](raw: bytes | None, schema: type[T]) -> T | None:
    if raw is None:
        return None
    try:
        return schema.model_validate_json(raw)
    except ValidationError:
        return None


def _as_float32(vector: Sequence[float]) -> list[float]:
    """Arredonda para float32, o mesmo formato do cache: com ou sem cache, o vetor é igual."""
    return array("f", vector).tolist()


def _encode_vector(vector: Sequence[float]) -> bytes:
    return array("f", vector).tobytes()


def _decode_vector(raw: bytes | None, dimensions: int) -> list[float] | None:
    if raw is None or len(raw) != dimensions * 4:
        return None
    values = array("f")
    values.frombytes(raw)
    return values.tolist()
