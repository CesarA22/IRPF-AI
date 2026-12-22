"""Extrator documental v0 (#91): layout conhecido → parser determinístico → conferência em código.

- O tipo sai do título do documento (o Classificador do #92 substitui isto depois).
- Sem layout conhecido: o ``fallback`` (LLM via gateway, structured outputs) pode propor
  campos, mas só quando houver crédito; desligado, o documento vai para revisão. O que o
  fallback propõe passa pelas MESMAS conferências do tipo: o LLM nunca decide valor.
- Campo com confiança abaixo de ``LIMIAR_CONFIANCA`` (OCR ruim) leva o documento à revisão.
"""

from __future__ import annotations

from collections.abc import Callable
from types import ModuleType
from typing import cast

from irpf_ai.agents.extrator import darf, informe_pj
from irpf_ai.agents.extrator.leitura import Linha, linhas
from irpf_ai.agents.extrator.modelos import (
    LIMIAR_CONFIANCA,
    DocumentoEntrada,
    Extracao,
    TipoExtraido,
)

TIPOS: dict[str, ModuleType] = {informe_pj.TIPO: informe_pj, darf.TIPO: darf}
Fallback = Callable[[DocumentoEntrada], Extracao | None]


def identificar(ls: list[Linha]) -> ModuleType | None:
    """Pelo título, nas primeiras linhas. A ordem importa: informe antes de DARF."""
    cabecalho = " ".join(linha.chave for linha in ls[:15])
    for modulo in (informe_pj, darf):
        if modulo.TITULO.search(cabecalho):
            return modulo
    return None


def _conferir(ext: Extracao, doc: DocumentoEntrada) -> Extracao:
    modulo = TIPOS[cast(str, ext.tipo_codigo)]
    modulo.validar(ext, doc.ano_calendario)
    for nome, c in ext.campos.items():
        if c.confianca < LIMIAR_CONFIANCA:
            ext.revisar(f"{nome}: confiança abaixo de {LIMIAR_CONFIANCA}")
    return ext


def extrair(doc: DocumentoEntrada, *, fallback: Fallback | None = None) -> Extracao:
    ls = linhas(doc)
    modulo = identificar(ls)
    if modulo is not None:
        ext = Extracao(doc.id, cast(TipoExtraido, modulo.TIPO))
        modulo.extrair(ls, ext)
        return _conferir(ext, doc)
    if fallback is not None:
        proposta = fallback(doc)
        if proposta is not None and proposta.tipo_codigo in TIPOS:
            proposta.metodo = "llm"
            return _conferir(proposta, doc)
    ext = Extracao(doc.id, None, metodo="nenhum")
    ext.revisar("layout não reconhecido" + ("" if fallback else "; fallback LLM desligado"))
    return ext
