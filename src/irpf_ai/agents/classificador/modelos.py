"""Contrato do Classificador primário (#92): entrada, taxonomia do Grafo 1 e proposta.

A proposta nunca carrega texto do documento: só códigos do Grafo 1, números de página e de
linha e frases fixas. O texto que chega já está pseudonimizado (ingestão, #5), mas nome,
endereço e valores continuam sendo dados do cliente e não saem daqui.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

VERSAO = "classificador-0.4"

Valor = str | int | Decimal | date
Camada = Literal["extrator", "regra_titulo", "nenhuma"]


@dataclass(frozen=True)
class DocumentoParaClassificar:
    """O que o Classificador lê de um documento ingerido (#5) e extraído (#91).

    ``tipo_extraido`` é o layout que o parser do Extrator reconheceu (``Extracao.tipo_codigo``);
    ``campos`` são os valores extraídos, usados só quando ``extracao_status == "ok"``.
    ``membros`` são os ``id_pseudonimo`` (64 hex) do titular e dos dependentes do dossiê, para
    achar o papel deles no documento.
    """

    id: str
    paginas: tuple[str, ...]
    tipo_extraido: str | None = None
    extracao_status: Literal["ok", "revisao"] | None = None
    campos: Mapping[str, Valor] = field(default_factory=dict)
    membros: frozenset[str] = frozenset()


@dataclass(frozen=True)
class TipoNaTaxonomia:
    codigo: str
    nome: str
    secoes: tuple[int, ...]  # SUBSIDIA aprovados, em ordem
    pasta: str | None  # TipoDocumento.pasta (seed privado); None se não cadastrada


@dataclass(frozen=True)
class Taxonomia:
    """Recorte aprovado do Grafo 1 que o Classificador usa."""

    tipos: Mapping[str, TipoNaTaxonomia]
    fora_do_escopo: frozenset[int]  # SecaoDeclaracao com em_escopo = false (ex.: 14)


@dataclass(frozen=True)
class Evidencia:
    """Onde a regra achou o tipo: página e linha (contadas de 1), nunca o texto."""

    pagina: int
    linha: int
    regra: str  # id fixo da regra (ex.: "TD-DARF/titulo-1")


@dataclass(frozen=True)
class Classificacao:
    documento_id: str
    tipo_codigo: str | None
    secoes: tuple[int, ...]
    pasta: str | None
    camada: Camada
    confianca: float
    justificativa: tuple[str, ...]  # frases fixas, sem conteúdo do documento
    fontes: tuple[str, ...]  # refs `Label:chave` do Grafo 1 (ADR 0002)
    evidencias: tuple[Evidencia, ...] = ()
    candidatos: tuple[str, ...] = ()  # na abstenção por ambiguidade
    abstencao: str | None = None  # motivo fixo; None = há proposta
    fora_do_escopo: bool = False  # alguma seção com em_escopo = false: só sinalizada
    status: Literal["proposto"] = "proposto"
    versao: str = VERSAO

    @property
    def proposta(self) -> bool:
        return self.abstencao is None
