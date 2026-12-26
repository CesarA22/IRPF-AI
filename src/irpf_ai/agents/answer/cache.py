"""Cache de resposta (ADR 0002, seção 7): por pergunta autônoma normalizada + `versao_carga`.

A chave inclui a versão da carga, as versões dos prompts, a do agente e o commit do build:
trocar qualquer uma invalida por construção, sem rotina de limpeza. Só respostas acima do limiar entram (quem
chama decide); abstenções nunca. Falha do Redis vira aviso e a resposta segue sem cache.
"""

import hashlib
import json
from collections.abc import Mapping
from typing import Protocol

from pydantic import BaseModel, ValidationError
from redis.exceptions import RedisError

from irpf_ai.agents.answer.routes.tools import normalizar
from irpf_ai.agents.contract import AnswerResult
from irpf_ai.core.logging import get_logger

log = get_logger("irpf_ai.agents.answer")

PREFIXO = "irpf:resposta:v1:"


class RedisLike(Protocol):
    async def get(self, name: str) -> bytes | str | None: ...

    async def set(self, name: str, value: bytes, ex: int | None = None) -> object: ...


class EntradaCache(BaseModel):
    request_id: str  # requisição que produziu a resposta
    result: AnswerResult
    build: str = ""  # commit do build que gravou (conferido de novo na leitura)
    # Resposta só com os fatos porque o LLM estava indisponível: servida enquanto ele estiver
    # fora (ou desligado); com ele de volta, é recalculada para ganhar a explicação.
    explicacao_omitida: bool = False


def chave(
    pergunta: str,
    *,
    versao_carga: str,
    agent_version: str,
    prompt_versions: Mapping[str, str],
    build: str,
) -> str:
    partes = {
        "pergunta": normalizar(pergunta),
        "versao_carga": versao_carga,
        "agent_version": agent_version,
        # Commit do build: todo deploy invalida o cache, mesmo que alguém esqueça de subir a
        # versão do agente depois de mudar roteamento ou verificação (achado do #52).
        "build": build,
        "prompts": dict(sorted(prompt_versions.items())),
    }
    canonico = json.dumps(partes, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return PREFIXO + hashlib.sha256(canonico.encode()).hexdigest()


class CacheRespostas:
    def __init__(self, redis: RedisLike, *, ttl_s: int) -> None:
        self._redis = redis
        self._ttl_s = ttl_s

    async def ler(self, chave_: str) -> EntradaCache | None:
        try:
            bruto = await self._redis.get(chave_)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("resposta_cache_indisponivel", op="get", error_type=type(exc).__name__)
            return None
        if bruto is None:
            return None
        try:
            return EntradaCache.model_validate_json(bruto)
        except ValidationError:
            # Contrato mudou desde a gravação: trata como ausente.
            return None

    async def gravar(self, chave_: str, entrada: EntradaCache) -> None:
        try:
            await self._redis.set(chave_, entrada.model_dump_json().encode(), ex=self._ttl_s)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("resposta_cache_indisponivel", op="set", error_type=type(exc).__name__)
