"""Varredura só de leitura do que já está gravado pelo chat (#254): quantos CPFs ficaram em
claro pela regra do chat (a de sempre e a passada flexível da #254), e onde.

- Lê a conversa (`conversas.titulo`, `mensagens.conteudo` e `resultado`), a auditoria
  (`chat_audit`), o retrato congelado do link (`compartilhamentos.snapshot`), o comentário do
  feedback e, com `REDIS_URL`, a memória do chat no Redis (`chat:conv:*`, só SCAN e LRANGE).
  Nada é gravado: a sessão do Postgres é `default_transaction_read_only`.
- O relatório traz só contagens, ids e posições (decisão do Maestro na #254): nunca o CPF nem
  parte dele. O link aparece pelo id da conversa, nunca pelo token, que dá acesso ao retrato.
  A chave do JSON só aparece se for só de letras.
- A chave da contagem é fixa e de mentira: o token não importa, só se a troca aconteceria.

Uso, com a URL do banco do ambiente no `DATABASE_PUBLIC_URL` (ou `DATABASE_URL`):
`railway run -e development -s Postgres -- uv run python -m irpf_ai.db.varredura_cpf`
"""

import asyncio
import json
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import Column, Table, select
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from irpf_ai.core.security import pseudonimizar_preservando, pseudonimizar_texto
from irpf_ai.db.models import chat_audit, chat_feedback, compartilhamentos, conversas, mensagens

_CHAVE = SecretStr("varredura-so-conta-e-nunca-grava-nada")
_TOKEN = re.compile(r"(<cpf:[0-9a-f]{64}>)")
_CHAVE_LEGIVEL = re.compile(r"[a-z_]{1,40}")


@dataclass(frozen=True, slots=True)
class Achado:
    """Os CPFs em claro de um texto: quantos pela regra de sempre, quantos ao todo (com a
    passada flexível) e onde começam no texto (None se a troca não alinha com o original)."""

    estreita: int
    total: int
    posicoes: list[int] | None


def _tokens(texto: str) -> int:
    return len(_TOKEN.findall(texto))


def contar(texto: str) -> Achado:
    """Quantos CPFs `pseudonimizar_preservando` trocaria no texto gravado, e onde, sem guardar o
    CPF: o token novo é alinhado com o trecho do original que ele cobre."""
    antes = _tokens(texto)
    estreita = _tokens(pseudonimizar_texto(texto, _CHAVE)) - antes
    gravada = pseudonimizar_preservando(texto, _CHAVE)
    total = _tokens(gravada) - antes
    if total <= 0:
        return Achado(estreita, 0, [])
    velhos = set(_TOKEN.findall(texto))
    partes = _TOKEN.split(gravada)
    molde = "".join(
        re.escape(p) if i % 2 == 0 or p in velhos else "(.+?)" for i, p in enumerate(partes)
    )
    casado = re.fullmatch(molde, texto, re.DOTALL)
    if casado is None or casado.lastindex is None:
        return Achado(estreita, total, None)
    return Achado(estreita, total, [casado.start(g) for g in range(1, casado.lastindex + 1)])


def textos(valor: Any, caminho: str) -> Iterator[tuple[str, str]]:
    """Cada texto de um valor do JSON (as chaves também), com o caminho. A chave só entra no
    caminho se for só de letras: senão, a posição dela."""
    if isinstance(valor, str):
        yield caminho, valor
    elif isinstance(valor, dict):
        for i, (chave, item) in enumerate(valor.items()):
            nome = chave if _CHAVE_LEGIVEL.fullmatch(chave) else f"#{i}"
            yield f"{caminho}.{nome}<chave>", chave
            yield from textos(item, f"{caminho}.{nome}")
    elif isinstance(valor, list):
        for i, item in enumerate(valor):
            yield from textos(item, f"{caminho}[{i}]")


@dataclass(slots=True)
class Contagem:
    lidos: int = 0
    com_cpf: int = 0
    estreita: int = 0
    total: int = 0
    detalhes: list[str] = field(default_factory=list)


# (tabela, coluna que identifica a linha, colunas lidas). O link é identificado pela conversa.
_ALVOS: tuple[tuple[Table, Column[Any], tuple[str, ...]], ...] = (
    (conversas, conversas.c.id, ("titulo",)),
    (mensagens, mensagens.c.id, ("conteudo", "resultado")),
    (
        chat_audit,
        chat_audit.c.id,
        ("question", "answer", "abstention_reason", "error_code", "route", "result"),
    ),
    (compartilhamentos, compartilhamentos.c.conversa_id, ("snapshot",)),
    (chat_feedback, chat_feedback.c.id, ("comentario",)),
)


async def varrer(engine: AsyncEngine) -> dict[str, Contagem]:
    """Lê as tabelas do chat e conta os CPFs em claro por coluna."""
    contagens = {f"{t.name}.{c}": Contagem() for t, _, colunas in _ALVOS for c in colunas}
    async with engine.connect() as conn:
        for tabela, ident, colunas in _ALVOS:
            consulta = select(ident.label("ident"), *(tabela.c[c] for c in colunas))
            async for linha in await conn.stream(consulta):
                for coluna in colunas:
                    valor = getattr(linha, coluna)
                    if valor is None:
                        continue
                    chave = f"{tabela.name}.{coluna}"
                    contagem = contagens[chave]
                    contagem.lidos += 1
                    achou = False
                    for caminho, texto in textos(valor, "$"):
                        achado = contar(texto)
                        if not achado.total:
                            continue
                        achou = True
                        contagem.estreita += achado.estreita
                        contagem.total += achado.total
                        onde = achado.posicoes if achado.posicoes is not None else "sem posição"
                        contagem.detalhes.append(f"{chave} id={linha.ident} {caminho} em {onde}")
                    contagem.com_cpf += achou
    return contagens


async def varrer_memoria(redis: Redis) -> Contagem:
    """Lê a memória do chat no Redis (só SCAN e LRANGE) e conta os CPFs em claro por turno."""
    contagem = Contagem()
    async for chave in redis.scan_iter(match="chat:conv:*", count=500):
        contagem.lidos += 1
        achou = False
        for i, item in enumerate(await redis.lrange(chave, 0, -1)):
            try:
                turno = json.loads(item)
            except (ValueError, TypeError):
                continue
            texto = turno.get("content") if isinstance(turno, dict) else None
            if not isinstance(texto, str) or not (achado := contar(texto)).total:
                continue
            achou = True
            contagem.estreita += achado.estreita
            contagem.total += achado.total
            onde = achado.posicoes if achado.posicoes is not None else "sem posição"
            nome = chave.decode() if isinstance(chave, bytes) else chave
            contagem.detalhes.append(f"redis {nome} turno {i} ({turno.get('role')}) em {onde}")
        contagem.com_cpf += achou
    return contagem


def _url() -> str:
    url = os.environ.get("DATABASE_PUBLIC_URL") or os.environ.get("DATABASE_URL") or ""
    for prefixo in ("postgresql+asyncpg://", "postgresql://", "postgres://"):
        if url.startswith(prefixo):
            return "postgresql+asyncpg://" + url.removeprefix(prefixo)
    msg = "sem DATABASE_PUBLIC_URL nem DATABASE_URL do Postgres"
    raise SystemExit(msg)


def relatorio(contagens: dict[str, Contagem]) -> list[str]:
    """As linhas do relatório: contagens, ids e posições, nunca o CPF."""
    linhas = ["## varredura #254, só leitura: CPFs em claro pela regra do chat"]
    for chave, c in contagens.items():
        linhas.append(
            f"## {chave}: lidos {c.lidos} | com CPF em claro {c.com_cpf} | CPFs {c.total} "
            f"(regra de sempre {c.estreita}, só a flexível {c.total - c.estreita})"
        )
    linhas += [f"   {d}" for c in contagens.values() for d in c.detalhes]
    total = sum(c.total for c in contagens.values())
    linhas.append(f"## total: {total} CPF(s) em claro")
    return linhas


def motor_so_leitura(url: str, connect_args: dict[str, Any] | None = None) -> AsyncEngine:
    """O engine da varredura: toda transação da sessão é READ ONLY (o Postgres recusa a escrita)."""
    args = dict(connect_args or {})
    args["server_settings"] = {
        **args.get("server_settings", {}),
        "default_transaction_read_only": "on",
    }
    return create_async_engine(url, connect_args=args)


async def _principal() -> None:
    engine = motor_so_leitura(_url())
    try:
        contagens = await varrer(engine)
    finally:
        await engine.dispose()
    if url_redis := os.environ.get("REDIS_URL"):
        redis = Redis.from_url(url_redis, decode_responses=True)
        try:
            contagens["redis.chat:conv"] = await varrer_memoria(redis)
        finally:
            await redis.aclose()
    sys.stdout.write("\n".join(relatorio(contagens)) + "\n")


if __name__ == "__main__":
    sys.exit(asyncio.run(_principal()))
