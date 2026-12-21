"""Custo estimado por chamada e acumulador de consumo por escopo (`track_usage`)."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from irpf_ai.core.config import ModelPrice
from irpf_ai.llm.types import Usage


def estimate_cost(
    prices: Mapping[str, ModelPrice],
    model: str,
    *,
    input_tokens: int,
    cached_input_tokens: int = 0,
    output_tokens: int = 0,
) -> float | None:
    """Custo em USD pela tabela `LLM_PRICES`; None se o modelo não tem preço."""
    price = prices.get(model)
    if price is None:
        return None
    cached = min(cached_input_tokens, input_tokens)
    cached_price = price.input if price.cached_input is None else price.cached_input
    total = (
        (input_tokens - cached) * price.input + cached * cached_price + output_tokens * price.output
    )
    return total / 1_000_000


@dataclass
class UsageTracker:
    """Acumula o consumo de todas as chamadas feitas dentro de um `track_usage()`."""

    calls: list[Usage] = field(default_factory=list)

    @property
    def total_cost_usd(self) -> float:
        """Soma dos custos conhecidos. Confira `unpriced_calls` antes de reportar como total."""
        return sum(u.cost_usd for u in self.calls if u.cost_usd is not None)

    @property
    def unpriced_calls(self) -> int:
        return sum(1 for u in self.calls if u.cost_usd is None and not u.cached)

    @property
    def input_tokens(self) -> int:
        return sum(u.input_tokens for u in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(u.output_tokens for u in self.calls)

    @property
    def cache_hits(self) -> int:
        return sum(1 for u in self.calls if u.cached)


_trackers: ContextVar[tuple[UsageTracker, ...]] = ContextVar("llm_usage_trackers", default=())


@contextmanager
def track_usage() -> Iterator[UsageTracker]:
    """Acumula o consumo das chamadas feitas dentro do bloco, inclusive em tarefas criadas
    nele (`asyncio.gather`). Escopos aninhados recebem a chamada nos dois níveis.

    ```python
    with track_usage() as uso:
        await pipeline()
    log.info("custo", usd=uso.total_cost_usd, chamadas=len(uso.calls))
    ```
    """
    tracker = UsageTracker()
    token = _trackers.set((*_trackers.get(), tracker))
    try:
        yield tracker
    finally:
        _trackers.reset(token)


def record_usage(usage: Usage) -> None:
    for tracker in _trackers.get():
        tracker.calls.append(usage)
