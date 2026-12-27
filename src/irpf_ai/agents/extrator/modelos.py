"""Contrato do Extrator documental (#91): entrada por página, campo com proveniência, resultado.

A entrada é o registro da ingestão (#5): texto por página JÁ pseudonimizado (CPF válido vira
``<cpf:HEX64>``, o mesmo HMAC do ``id_pseudonimo``) e ``confianca_ocr`` nula para texto nativo.
Todo campo extraído carrega página, trecho (a linha de onde saiu, já pseudonimizada) e
confiança. O LLM nunca decide valor: só propõe quando não há layout conhecido, e o código
confere tudo, inclusive o schema estrito de cada tipo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from irpf_ai.core.security import cnpj_valido

# Abaixo disto o campo é duvidoso e o documento vai para revisão (não para carga).
LIMIAR_CONFIANCA = 0.90

TipoExtraido = Literal[
    "TD-INFORME-RENDIMENTOS-PJ",
    "TD-DARF",
    "TD-INFORME-FINANCEIRO",
    "TD-RECIBO-DESPESA-DEDUTIVEL",
    "TD-RELATORIO-FONTES-PAGADORAS",
    "TD-RELACAO-DARFS",
    "TD-ATA-APROVACAO-LUCROS",
]
Valor = str | int | Decimal | date


# --------------------------------------------- tipos estritos dos schemas por tipo


def _pseudonimo(v: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", v):
        raise ValueError("pseudônimo fora do formato")
    return v


def _cnpj(v: str) -> str:
    if not (re.fullmatch(r"\d{14}", v) and cnpj_valido(v)):
        raise ValueError("CNPJ inválido")
    return v


def _pseudonimo_ou_cnpj(v: str) -> str:
    return _pseudonimo(v) if len(v) == 64 else _cnpj(v)


Pseudonimo = Annotated[str, AfterValidator(_pseudonimo)]
Cnpj = Annotated[str, AfterValidator(_cnpj)]
PseudonimoOuCnpj = Annotated[str, AfterValidator(_pseudonimo_ou_cnpj)]
Dinheiro = Annotated[Decimal, Field(ge=0)]
Ano = Annotated[int, Field(ge=2000, le=2100)]
Texto = Annotated[str, Field(min_length=1)]


# ------------------------------------------------------------- entrada e saída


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
    motivos: list[str] = field(default_factory=list)  # frases fixas: sem valor, CPF ou nome
    metodo: Literal["deterministico", "llm", "nenhum"] = "deterministico"

    def revisar(self, motivo: str) -> None:
        self.status = "revisao"
        if motivo not in self.motivos:
            self.motivos.append(motivo)

    def registrar(self, nome: str, novo: Campo, rotulo: str | None = None) -> None:
        """Primeira ocorrência fica; repetição idêntica (outra via) passa; repetição com outro
        valor manda o documento para revisão. ``rotulo``: nome fixo para o motivo, quando o
        nome do campo é dinâmico (ex.: saldos por produto)."""
        atual = self.campos.get(nome)
        if atual is None:
            self.campos[nome] = novo
        elif atual.valor != novo.valor:
            self.revisar(f"{rotulo or nome}: ocorrências com valores diferentes")

    def valor(self, nome: str) -> Valor | None:
        campo = self.campos.get(nome)
        return None if campo is None else campo.valor
