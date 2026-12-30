"""Gateway OpenAI: o único ponto do código que fala com a OpenAI.

- Responses API com structured outputs (Pydantic) para texto e visão; embeddings em lote.
- Modelo escolhido por nível (`tier`) a partir das variáveis OPENAI_MODEL_*; nada fixo no código.
- Timeout por tentativa (`LLM_TIMEOUT_S`) e, opcionalmente, prazo total da chamada (`timeout_s`):
  um instante absoluto, fixado na entrada, que limita cache, fila, tentativas, esperas e lotes.
- Retry com backoff exponencial e jitter só em erro transitório (429, 408, 409, 5xx, timeout,
  conexão). 429 por falta de cota não é transitório. `Retry-After` acima do teto ou além do
  prazo encerra com o erro tipado. O retry interno do SDK fica desligado.
- Limite de concorrência por gateway (`LLM_MAX_CONCURRENCY`). Em `embed`, a falha de um lote
  cancela os demais.
- Cache exato (Redis) por modelo + prompt (id, versão, hash) + entrada + schema; bypass por
  chamada (`cache=False`) ou global (`LLM_CACHE_ENABLED=false`).
- Um evento de log `llm_call` e um `Usage` por chamada, inclusive em erro, com modelo, latência,
  tokens e custo já pagos, sem conteúdo.
- `store=False`: a OpenAI não guarda as respostas.
"""

import asyncio
import base64
import hashlib
import json
import random
import time
from array import array
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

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
from irpf_ai.llm.cache import CachePolicy, LLMCache, RedisLLMCache, cache_key
from irpf_ai.llm.errors import (
    LLMConfigError,
    LLMEmbeddingDimensionError,
    LLMError,
    LLMQuotaError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequestError,
    LLMSchemaError,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUnavailableError,
)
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
from irpf_ai.llm.usage import estimate_cost, record_usage

log = get_logger("irpf_ai.llm")

_RETRY_AFTER_CAP_S = 30.0
# Conta sem crédito: o ERROR sai no máximo uma vez nesta janela por gateway (lotes e chamadas
# concorrentes não inundam o log); cada chamada continua com o seu `llm_call`.
_QUOTA_LOG_INTERVAL_S = 300.0
_QUOTA_CODES = frozenset({"insufficient_quota", "credit_balance_exhausted"})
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
        cache: bool | CachePolicy = True,
        max_output_tokens: int | None = None,
        timeout_s: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        temperature: float | None = None,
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
        reasoning_effort: ReasoningEffort | None = None,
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


@dataclass(slots=True)
class _Run:
    """Estado de UMA chamada pública: prazo absoluto e consumo somado entre tentativas e lotes.

    `deadline` está no relógio do loop (`loop.time()`), o mesmo de `asyncio.timeout_at`.
    """

    started: float
    deadline: float | None
    attempts: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    # Um lote falhou: os que ainda esperam vaga não saem mais (ver `_with_retries`).
    aborted: bool = False

    def add_tokens(self, *, input_tokens: int = 0, cached: int = 0, output: int = 0) -> None:
        self.input_tokens += input_tokens
        self.cached_input_tokens += cached
        self.output_tokens += output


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
        self._quota_logged_at: float | None = None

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
        cache: bool | CachePolicy = True,
        max_output_tokens: int | None = None,
        timeout_s: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        temperature: float | None = None,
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
            # Só com temperatura: as entradas já gravadas continuam valendo.
            key_extra={} if temperature is None else {"temperature": temperature},
            cache=cache,
            max_output_tokens=max_output_tokens,
            timeout_s=timeout_s,
            reasoning_effort=reasoning_effort,
            temperature=temperature,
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
        reasoning_effort: ReasoningEffort | None = None,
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
            reasoning_effort=reasoning_effort,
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
        cache: bool | CachePolicy,
        max_output_tokens: int | None,
        timeout_s: float | None,
        reasoning_effort: ReasoningEffort | None,
        temperature: float | None = None,
    ) -> StructuredResult[T]:
        run = self._start(timeout_s)
        use_cache = bool(cache) and self._cache is not None
        policy = cache if isinstance(cache, CachePolicy) else None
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
                "reasoning_effort": reasoning_effort,
                **key_extra,
            },
            policy,
        )
        message: EasyInputMessageParam = {"role": "user", "content": content}

        async def call(limit_s: float) -> ParsedResponse[T]:
            raw = await self._client.responses.with_raw_response.parse(
                model=model,
                instructions=rendered.system,
                input=[message],
                text_format=schema,
                max_output_tokens=omit if max_output_tokens is None else max_output_tokens,
                reasoning=omit if reasoning_effort is None else {"effort": reasoning_effort},
                temperature=omit if temperature is None else temperature,
                store=False,
                timeout=limit_s,
            )
            body = _json_body(raw.content)
            # O consumo conta antes de qualquer validação: recusa, resposta incompleta e saída
            # fora do schema também foram pagas.
            run.add_tokens(**_response_tokens(body))
            # Recusa e resposta incompleta são vistas no corpo, antes de o SDK tentar
            # interpretar um JSON truncado.
            _check_finish(body)
            try:
                return raw.parse()
            except (ValidationError, json.JSONDecodeError) as exc:
                msg = f"resposta fora do schema {schema.__name__}"
                raise LLMSchemaError(msg) from exc

        async def operation() -> tuple[T, bool]:
            if use_cache:
                [raw] = await self._cache_get([key])
                hit = _decode_model(raw, schema)
                if hit is not None:
                    return hit, True
            response = await self._with_retries(call, run=run, model=model)
            return _parsed_value(response, schema), False

        (value, cached), usage = await self._run(
            operation, run, kind=kind, model=model, prompt=prompt
        )
        if use_cache and not cached:
            if policy is None or policy.guardar_se is None or policy.guardar_se(value):
                first = await self._publish(
                    {key: value.model_dump_json().encode()},
                    lambda raw: _decode_model(raw, schema),
                    policy.ttl_s if policy else self._settings.llm_cache_ttl_s,
                    run.deadline,
                )
                value = first.get(key, value)
            else:  # não fica guardada, mas a que outra chamada igual guardou vale (#335)
                try:  # no prazo da chamada: sem tempo, vale a saída já validada, como em _publish
                    async with asyncio.timeout_at(run.deadline):
                        [raw] = await self._cache_get([key])
                except TimeoutError:
                    raw = None
                value = _decode_model(raw, schema) or value
        return StructuredResult(value=value, usage=usage)

    # ------------------------------------------------------------------ embeddings

    async def embed(
        self, texts: Sequence[str], *, cache: bool = True, timeout_s: float | None = None
    ) -> EmbeddingResult:
        model = self._require(self._settings.openai_embedding_model, "OPENAI_EMBEDDING_MODEL")
        dimensions = self._settings.openai_embedding_dimensions
        if any(not text.strip() for text in texts):
            msg = "texto vazio não tem embedding"
            raise ValueError(msg)
        run = self._start(timeout_s)
        keys = [
            cache_key({"kind": "embedding", "model": model, "dimensions": dimensions, "text": t})
            for t in texts
        ]
        use_cache = cache and self._cache is not None

        async def run_batch(numero: int, batch: list[str]) -> list[list[float]]:
            async def call(limit_s: float) -> CreateEmbeddingResponse:
                return await self._client.embeddings.create(
                    model=model, input=batch, dimensions=dimensions, timeout=limit_s
                )

            try:
                response = await self._with_retries(call, run=run, model=model)
            except BaseException:
                # Marca no mesmo passo em que a vaga é liberada: o lote da fila que acordar
                # com ela vê a marca antes de enviar.
                run.aborted = True
                raise
            run.add_tokens(input_tokens=response.usage.prompt_tokens)
            data = sorted(response.data, key=lambda item: item.index)
            # Índices exatos 0..n-1: repetido, lacuna ou fora da faixa trocaria vetores de
            # texto (e o cache repetiria a troca).
            if [d.index for d in data] != list(range(len(batch))) or any(
                len(d.embedding) != dimensions for d in data
            ):
                # Marca ANTES de levantar: nenhum lote da fila sai depois deste (critério da
                # #10). O erro leva só o lote e as dimensões, nunca texto.
                run.aborted = True
                raise LLMEmbeddingDimensionError(
                    lote=numero,
                    esperado=dimensions,
                    recebido=tuple(sorted({len(d.embedding) for d in data})),
                )
            return [_as_float32(d.embedding) for d in data]

        async def operation() -> tuple[tuple[list[list[float]], dict[str, bytes]], bool]:
            vectors: list[list[float] | None] = [None] * len(texts)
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
            results = await gather_or_cancel(
                [run_batch(n, b) for n, b in enumerate(batches, start=1)]
            )
            new_entries: dict[str, bytes] = {}
            for batch, batch_vectors in zip(batches, results, strict=True):
                for text, vector in zip(batch, batch_vectors, strict=True):
                    for i in pending[text]:
                        vectors[i] = vector
                    new_entries[keys[pending[text][0]]] = _encode_vector(vector)
            final = [v for v in vectors if v is not None]
            if len(final) != len(texts):
                msg = "embeddings faltando na resposta"
                raise LLMSchemaError(msg)
            return (final, new_entries), not batches

        ((final, new_entries), _), usage = await self._run(
            operation, run, kind="embedding", model=model, prompt=None
        )
        if use_cache:
            first = await self._publish(
                new_entries,
                lambda raw: _decode_vector(raw, dimensions),
                self._settings.llm_cache_ttl_s,
                run.deadline,
            )
            final = [first.get(key, vector) for key, vector in zip(keys, final, strict=True)]
        return EmbeddingResult(vectors=final, model=model, dimensions=dimensions, usage=usage)

    # ------------------------------------------------------------------ infraestrutura

    @staticmethod
    def _start(timeout_s: float | None) -> _Run:
        """Fixa o prazo absoluto da chamada na entrada, antes de cache e fila."""
        deadline = None if timeout_s is None else _now() + timeout_s
        return _Run(started=time.perf_counter(), deadline=deadline)

    async def _run[R](
        self,
        operation: Callable[[], Awaitable[tuple[R, bool]]],
        run: _Run,
        *,
        kind: CallKind,
        model: str,
        prompt: PromptRef | None,
    ) -> tuple[tuple[R, bool], Usage]:
        """Roda `operation` dentro do prazo e fecha o consumo uma única vez, com ou sem erro."""
        try:
            async with asyncio.timeout_at(run.deadline):
                result = await operation()
        except TimeoutError as exc:
            error = LLMTimeoutError("prazo da chamada esgotado")
            self._finish(run, kind, model, prompt, error=error)
            raise error from exc
        except BaseException as exc:
            self._finish(run, kind, model, prompt, error=exc)
            raise
        return result, self._finish(run, kind, model, prompt, cached=result[1])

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
        self, call: Callable[[float], Awaitable[R]], *, run: _Run, model: str
    ) -> R:
        """Executa `call(limite_s)` com retry em erro transitório, dentro do prazo de `run`.

        O limite da tentativa é calculado depois de obter a vaga do semáforo: tempo na fila
        conta no prazo. Sem prazo, vale só `LLM_TIMEOUT_S` por tentativa.
        """
        attempt = 0
        while True:
            attempt += 1
            try:
                async with self._semaphore:
                    if run.aborted:
                        # Outro lote desta chamada já falhou; `gather_or_cancel` levanta o
                        # erro dele e ignora os cancelados.
                        raise asyncio.CancelledError
                    limit_s = self._attempt_limit(run.deadline)
                    run.attempts += 1
                    return await call(limit_s)
            except openai.OpenAIError as exc:
                failure = _classify(exc)
                if isinstance(failure.error, LLMQuotaError):
                    self._log_quota(model)
                delay = self._retry_delay(failure, attempt, run.deadline)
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

    def _log_quota(self, model: str) -> None:
        agora = time.monotonic()
        if self._quota_logged_at is None or agora - self._quota_logged_at >= _QUOTA_LOG_INTERVAL_S:
            self._quota_logged_at = agora
            log.error("conta OpenAI sem crédito", model=model)

    def _attempt_limit(self, deadline: float | None) -> float:
        per_attempt = self._settings.llm_timeout_s
        if deadline is None:
            return per_attempt
        remaining = deadline - _now()
        if remaining <= 0:
            msg = "prazo da chamada esgotado"
            raise LLMTimeoutError(msg)
        return min(per_attempt, remaining)

    def _retry_delay(self, failure: _Failure, attempt: int, deadline: float | None) -> float | None:
        """Espera antes da próxima tentativa, ou None se não vale (ou não cabe) tentar de novo.

        Um `Retry-After` acima do teto não vira backoff curto: o provedor pediu para esperar,
        então a chamada encerra com o erro tipado em vez de antecipar a tentativa.
        """
        if not failure.transient or attempt > self._settings.llm_max_retries:
            return None
        delay = failure.retry_after
        if delay is None:
            base = self._settings.llm_retry_base_s * 2 ** (attempt - 1)
            delay = min(self._settings.llm_retry_max_s, base) * (0.5 + 0.5 * self._jitter())
        elif delay > _RETRY_AFTER_CAP_S:
            return None
        if deadline is not None and _now() + delay >= deadline:
            return None
        return delay

    def _finish(
        self,
        run: _Run,
        kind: CallKind,
        model: str,
        prompt: PromptRef | None,
        *,
        cached: bool = False,
        error: BaseException | None = None,
    ) -> Usage:
        """Registra o `Usage` da chamada (uma vez, com ou sem erro) e o evento `llm_call`."""
        cost = (
            0.0
            if cached
            else estimate_cost(
                self._settings.llm_prices,
                model,
                input_tokens=run.input_tokens,
                cached_input_tokens=run.cached_input_tokens,
                output_tokens=run.output_tokens,
            )
        )
        usage = Usage(
            kind=kind,
            model=model,
            prompt_id=prompt.id if prompt else None,
            prompt_version=prompt.version if prompt else None,
            input_tokens=run.input_tokens,
            cached_input_tokens=run.cached_input_tokens,
            output_tokens=run.output_tokens,
            cost_usd=cost,
            latency_ms=round((time.perf_counter() - run.started) * 1000, 1),
            cached=cached,
            attempts=run.attempts,
            error=None if error is None else type(error).__name__,
        )
        record_usage(usage)
        if error is None:
            log.info("llm_call", **usage.model_dump(exclude_none=True))
        else:
            log.warning("llm_call", **usage.model_dump(exclude_none=True))
        return usage

    async def _cache_get(self, keys: Sequence[str]) -> list[bytes | None]:
        if self._cache is None:
            return [None] * len(keys)
        try:
            return await self._cache.get_many(keys)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("llm_cache_indisponivel", op="get", error_type=type(exc).__name__)
            return [None] * len(keys)

    async def _publish[V](
        self,
        items: Mapping[str, bytes],
        decode: Callable[[bytes], V | None],
        ttl_s: int,
        deadline: float | None,
    ) -> dict[str, V]:
        """Grava as saídas novas. Devolve as que uma chamada igual gravou enquanto esta corria: a
        primeira vale, e quem chama responde com ela.

        O resultado já existe, então falha ou fim do prazo aqui só viram aviso."""
        first: dict[str, V] = {}
        if self._cache is None or not items:
            return first
        try:
            async with asyncio.timeout_at(deadline):
                unreadable: dict[str, bytes] = {}
                for key, raw in (await self._cache.add_many(items, ttl_s)).items():
                    value = decode(raw)
                    if value is None:  # o contrato mudou desde a gravação: troca
                        unreadable[key] = items[key]
                    else:
                        first[key] = value
                await self._cache.set_many(unreadable, ttl_s)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("llm_cache_indisponivel", op="set", error_type=type(exc).__name__)
        return first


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
        if _is_quota(exc):
            # Antes do 429 genérico: sem crédito, repetir só gasta tempo (e não muda nada).
            error = LLMQuotaError(f"conta do provedor sem crédito (HTTP {status})")
            return _Failure(error, transient=False, retry_after=None)
        if status == 429:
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


def _is_quota(exc: openai.APIStatusError) -> bool:
    """`code` ou `type` do erro indicam conta sem crédito (o provedor usa os dois campos)."""
    marcas = {exc.code, getattr(exc, "type", None)}
    body = exc.body
    if isinstance(body, dict):
        erro = body.get("error", body)
        if isinstance(erro, dict):
            marcas |= {erro.get("code"), erro.get("type")}
    return not _QUOTA_CODES.isdisjoint(m for m in marcas if isinstance(m, str))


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
        # Acima do teto também volta: quem decide é `_retry_delay`, que encerra em vez de
        # trocar a espera pedida por um backoff curto.
        if seconds >= 0:
            return seconds
    return None


def _now() -> float:
    """Relógio do loop: o mesmo de `asyncio.timeout_at`."""
    return asyncio.get_running_loop().time()


async def gather_or_cancel[R](coros: Sequence[Coroutine[object, object, R]]) -> list[R]:
    """Como `gather`, mas na primeira falha cancela e aguarda as demais antes de levantar.

    Assim nenhum lote segue consumindo cota depois que a chamada já falhou.
    """
    tasks = [asyncio.create_task(c) for c in coros]
    if not tasks:
        return []
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    for task in tasks:
        if not task.cancelled() and (exc := task.exception()) is not None:
            raise exc
    return [task.result() for task in tasks]


def _json_body(content: bytes) -> dict[str, Any]:
    try:
        body = json.loads(content)
    except json.JSONDecodeError as exc:
        msg = "corpo de resposta inválido"
        raise LLMSchemaError(msg) from exc
    if not isinstance(body, dict):
        msg = "corpo de resposta inválido"
        raise LLMSchemaError(msg)
    return body


def _response_tokens(body: Mapping[str, Any]) -> dict[str, int]:
    usage = body.get("usage") or {}
    details = usage.get("input_tokens_details") or {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "cached": int(details.get("cached_tokens") or 0),
        "output": int(usage.get("output_tokens") or 0),
    }


def _check_finish(body: Mapping[str, Any]) -> None:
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
        if reason == "max_output_tokens":
            raise LLMTruncatedError(msg)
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
