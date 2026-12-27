"""Gateway LLM (OpenAI): o único ponto do código que fala com a OpenAI.

Uso típico:

```python
from irpf_ai.llm import get_gateway, load_prompt, track_usage

gateway = get_gateway(settings)
prompt = load_prompt("estruturacao.extrair_entidades", "v1")
with track_usage() as uso:
    result = await gateway.generate_structured(
        prompt=prompt, variables={"texto": trecho}, schema=Entidades, tier="strong"
    )
    vetores = await gateway.embed(textos)
await gateway.aclose()
```

Modelos só por variável de ambiente (OPENAI_MODEL_FAST/STRONG/VISION, OPENAI_EMBEDDING_MODEL).
Em testes, use `FakeLLMGateway`: nenhum teste unitário chama a API real. Detalhes em
`docs/llm-gateway.md`.
"""

from irpf_ai.llm.cache import CachePolicy, InMemoryLLMCache, LLMCache, RedisLLMCache
from irpf_ai.llm.errors import (
    LLMConfigError,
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
from irpf_ai.llm.fake import FakeCall, FakeLLMGateway
from irpf_ai.llm.gateway import LLMGateway, OpenAIGateway, gather_or_cancel, get_gateway
from irpf_ai.llm.prompts import PromptRef, RenderedPrompt, load_prompt
from irpf_ai.llm.types import (
    EmbeddingResult,
    ImageInput,
    ReasoningEffort,
    StructuredResult,
    Tier,
    Usage,
)
from irpf_ai.llm.usage import UsageTracker, estimate_cost, track_usage

__all__ = [
    "CachePolicy",
    "EmbeddingResult",
    "FakeCall",
    "FakeLLMGateway",
    "ImageInput",
    "InMemoryLLMCache",
    "LLMCache",
    "LLMConfigError",
    "LLMError",
    "LLMGateway",
    "LLMQuotaError",
    "LLMRateLimitError",
    "LLMRefusalError",
    "LLMRequestError",
    "LLMSchemaError",
    "LLMTimeoutError",
    "LLMTruncatedError",
    "LLMUnavailableError",
    "OpenAIGateway",
    "PromptRef",
    "ReasoningEffort",
    "RedisLLMCache",
    "RenderedPrompt",
    "StructuredResult",
    "Tier",
    "Usage",
    "UsageTracker",
    "estimate_cost",
    "gather_or_cancel",
    "get_gateway",
    "load_prompt",
    "track_usage",
]
