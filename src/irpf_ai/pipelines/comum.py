"""Tipos e utilitários compartilhados pelas etapas do pipeline de conhecimento."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

TipoUnidade = Literal["secao_pagina", "pergunta", "slide"]
MetodoExtracao = Literal["html", "pdf_texto", "pdf_texto+visao"]


class Unidade(BaseModel):
    """Menor unidade citável extraída de uma fonte, com proveniência.

    Vira candidata a ``Dispositivo`` na estruturação; ``id`` é a chave estável.
    """

    id: str
    fonte_id: str
    tipo: TipoUnidade
    titulo: str
    texto: str
    hierarquia: list[str] = Field(default_factory=list)
    url: str | None = None
    ancora: str | None = None
    pagina: int | None = None
    slide: int | None = None
    numero: int | None = None
    capitulo: str | None = None
    secoes_sugeridas: list[int] = Field(default_factory=list)
    ano_calendario: int | None = None
    capturado_em: datetime
    hash_origem: str
    metodo: MetodoExtracao
    pendente_visao: bool = False
    # identificador_no_slide (revisão humana), sem_visao ou falha_visao
    motivo_pendencia: str | None = None

    @property
    def hash_texto(self) -> str:
        return sha256_texto(self.texto)


def sha256_bytes(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


def sha256_texto(texto: str) -> str:
    return sha256_bytes(texto.encode("utf-8"))


def agora() -> datetime:
    return datetime.now(UTC)


def hoje() -> date:
    return agora().date()


def sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def normalizar_titulo(texto: str) -> str:
    """Maiúsculas, sem acento, travessões viram hífen e espaços colapsados."""
    t = sem_acento(texto).upper()
    t = re.sub(r"[\u2012\u2013\u2014\u2015\u2212]", "-", t)
    t = re.sub(r"\s*-\s*", " - ", t)
    return re.sub(r"\s+", " ", t).strip()


def slugificar(texto: str) -> str:
    t = sem_acento(texto).lower()
    t = re.sub(r"[^a-z0-9]+", "-", t)
    return t.strip("-") or "secao"


def escrever_jsonl(caminho: Path, registros: Iterable[BaseModel]) -> int:
    """Escreve de forma atômica (arquivo temporário + rename). Devolve a contagem."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    n = 0
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        for r in registros:
            f.write(r.model_dump_json())
            f.write("\n")
            n += 1
    tmp.replace(caminho)
    return n


def ler_jsonl[M: BaseModel](caminho: Path, modelo: type[M]) -> Iterator[M]:
    with caminho.open(encoding="utf-8") as f:
        for linha in f:
            if linha.strip():
                yield modelo.model_validate(json.loads(linha))


def ultimo_snapshot(raiz: Path) -> Path | None:
    """Diretório de captura mais recente (nomes ``AAAA-MM-DD``) sob ``raiz``."""
    if not raiz.is_dir():
        return None
    datas = sorted(
        p for p in raiz.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
    )
    return datas[-1] if datas else None
