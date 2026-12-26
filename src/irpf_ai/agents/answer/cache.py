"""Cache da explicação gerada (ADR 0002, seção 7).

A ferramenta consulta o grafo em toda pergunta. O que se reaproveita é só a prosa do modelo, já
verificada, e a chave é o que a produziu: a pergunta, os fatos, o modelo e as versões. Se um fato
muda, a chave é outra, e por isso nenhuma escrita no grafo precisa avisar o cache (#277).
"""

import asyncio
import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict, ValidationError
from redis.exceptions import RedisError

from irpf_ai.agents.contract import ClaimOut, VerificationStep
from irpf_ai.core.logging import get_logger

log = get_logger("irpf_ai.agents.answer")

PREFIXO = "irpf:explicacao:v1:"
# Nesta hora os fatos já estão verificados: um Redis lento não pode segurar a resposta.
LEITURA_S = 0.3


class RedisLike(Protocol):
    async def get(self, name: str) -> bytes | str | None: ...

    async def set(self, name: str, value: bytes, ex: int | None = None) -> object: ...


class ExplicacaoGuardada(BaseModel):
    """As frases que passaram e a trilha delas. Sem frase nenhuma, a decisão de não explicar."""

    model_config = ConfigDict(extra="forbid")

    request_id: str  # requisição que gerou a explicação
    claims: list[ClaimOut]
    passos: list[VerificationStep]
    componentes: dict[str, float]


def _mesma_pergunta(pergunta: str) -> str:
    """Caixa, espaço e pontuação no fim não mudam a pergunta. O resto fica: "-100" não é "+100"."""
    return " ".join(pergunta.casefold().split()).rstrip(" ?!.")


def chave(
    pergunta: str,
    fatos: Sequence[ClaimOut],
    *,
    modelo: str | None,
    limiar: float,
    agent_version: str,
    prompt_versions: Mapping[str, str],
    build: str,
) -> str:
    """Os fatos entram inteiros: texto, citações, confiança e sinalizações."""
    partes = {
        "pergunta": _mesma_pergunta(pergunta),
        "fatos": [f.model_dump(mode="json") for f in fatos],
        "modelo": modelo,
        "limiar": limiar,
        "agent_version": agent_version,
        "prompts": dict(prompt_versions),
        # Todo deploy recomeça o cache, mesmo que alguém esqueça de subir a versão do agente (#52).
        "build": build,
    }
    canonico = json.dumps(partes, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return PREFIXO + hashlib.sha256(canonico.encode()).hexdigest()


class CacheExplicacao:
    def __init__(self, redis: RedisLike, *, ttl_s: int) -> None:
        self._redis = redis
        self._ttl_s = ttl_s

    async def ler(self, chave_: str, *, timeout_s: float = LEITURA_S) -> ExplicacaoGuardada | None:
        """Redis lento ou fora do ar e entrada ilegível valem como cache vazio."""
        try:
            async with asyncio.timeout(timeout_s):
                bruto = await self._redis.get(chave_)
            return None if bruto is None else ExplicacaoGuardada.model_validate_json(bruto)
        except (RedisError, OSError, TimeoutError, ValidationError) as exc:
            log.warning("explicacao_cache_indisponivel", op="get", error_type=type(exc).__name__)
            return None

    async def gravar(self, chave_: str, explicacao: ExplicacaoGuardada) -> None:
        try:
            await self._redis.set(chave_, explicacao.model_dump_json().encode(), ex=self._ttl_s)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("explicacao_cache_indisponivel", op="set", error_type=type(exc).__name__)
