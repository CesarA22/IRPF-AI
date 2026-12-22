"""Contrato do Extrator documental (#91): entrada por página, campo com proveniência, resultado.

A entrada é o registro da ingestão (#5): texto por página JÁ pseudonimizado (CPF válido vira
``<cpf:HEX64>``, o mesmo HMAC do ``id_pseudonimo``) e ``confianca_ocr`` nula para texto nativo.
Todo campo extraído carrega página, trecho (a linha de onde saiu, já pseudonimizada) e
confiança. O LLM nunca decide valor: só propõe quando não há layout conhecido, e o código
confere tudo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

# Abaixo disto o campo é duvidoso e o documento vai para revisão (não para carga).
LIMIAR_CONFIANCA = 0.90

TipoExtraido = Literal["TD-INFORME-RENDIMENTOS-PJ", "TD-DARF"]
Valor = str | int | Decimal | date


@dataclass(frozen=True)
class PaginaEntrada:
    numero: int
    texto: str
    confianca_ocr: float | None = None  # None: texto nativo do PDF


@dataclass(frozen=True)
class DocumentoEntrada:
    """O que o Extrator precisa do ``DocumentoGravado`` do #5."""

    id: str
    hash_sha256: str
    paginas: list[PaginaEntrada]
    ano_calendario: int | None = None  # informado na ingestão, se houver


@dataclass(frozen=True)
class Campo:
    valor: Valor
    pagina: int
    trecho: str
    confianca: float


@dataclass
class Extracao:
    documento_id: str
    tipo_codigo: TipoExtraido | None
    status: Literal["ok", "revisao"] = "ok"
    campos: dict[str, Campo] = field(default_factory=dict)
    motivos: list[str] = field(default_factory=list)  # sem valor, CPF ou nome
    metodo: Literal["deterministico", "llm", "nenhum"] = "deterministico"

    def revisar(self, motivo: str) -> None:
        self.status = "revisao"
        if motivo not in self.motivos:
            self.motivos.append(motivo)

    def valor(self, nome: str) -> Valor | None:
        campo = self.campos.get(nome)
        return None if campo is None else campo.valor
