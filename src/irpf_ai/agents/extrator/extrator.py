"""Extrator documental v0 (#91): layout conhecido → parser determinístico → conferência em código.

Ordem, por documento:
1. Sobrou CPF em claro em alguma página? Revisão, sem montar campo nem trecho e sem fallback.
2. Tipo pelo título (o Classificador do #92 substitui isto depois) e parser do layout.
   Sem layout conhecido, o ``fallback`` (LLM via gateway) pode propor campos, só com
   crédito; desligado, revisão.
3. Schema estrito do tipo (Decimal, datas, pseudônimo, CNPJ com DV, obrigatórios). Campo
   inválido sai da extração e o documento vai à revisão, sem ecoar o conteúdo.
4. Coerência do tipo (somas, ano-calendário) e confiança mínima por campo.
Um erro inesperado num documento vira revisão: o lote continua.
"""

from __future__ import annotations

from collections.abc import Callable
from types import ModuleType
from typing import cast

from pydantic import ValidationError

from irpf_ai.agents.extrator import darf, informe_pj
from irpf_ai.agents.extrator.leitura import Linha, linhas
from irpf_ai.agents.extrator.modelos import (
    LIMIAR_CONFIANCA,
    DocumentoEntrada,
    Extracao,
    TipoExtraido,
)
from irpf_ai.core.security import resta_cpf_em_claro

# Ordem de reconhecimento pelo título: do mais específico ao mais genérico.
ORDEM: tuple[ModuleType, ...] = (informe_pj, darf)
TIPOS: dict[str, ModuleType] = {m.TIPO: m for m in ORDEM}
Fallback = Callable[[DocumentoEntrada], Extracao | None]


def identificar(ls: list[Linha]) -> ModuleType | None:
    """Pelo título, nas primeiras linhas, na ``ORDEM``."""
    cabecalho = " ".join(linha.chave for linha in ls[:15])
    for modulo in ORDEM:
        if modulo.TITULO.search(cabecalho):
            return modulo
    return None


def _schema(ext: Extracao, modulo: ModuleType) -> None:
    try:
        modulo.Esquema.model_validate({n: c.valor for n, c in ext.campos.items()})
    except ValidationError as erro:
        for e in erro.errors(include_input=False, include_url=False):
            nome = str(e["loc"][0]) if e["loc"] else "documento"
            if e["type"] == "missing":
                ext.revisar(f"campo obrigatório ausente: {nome}")
            elif e["type"] == "extra_forbidden":
                ext.revisar(f"{nome}: campo fora do schema do tipo")
            elif e["type"] == "greater_than_equal":
                ext.revisar(f"{nome}: valor negativo")
            else:
                ext.revisar(f"{nome}: tipo ou formato inválido")
            ext.campos.pop(nome, None)  # o conteúdo inválido não segue adiante


def _conferir(ext: Extracao, doc: DocumentoEntrada) -> Extracao:
    for nome, c in list(ext.campos.items()):  # trecho ou valor de proposta com CPF: fora
        if resta_cpf_em_claro(c.trecho) or resta_cpf_em_claro(str(c.valor)):
            ext.campos.pop(nome)
            ext.revisar(f"{nome}: CPF em claro no trecho ou no valor")
    modulo = TIPOS[cast(str, ext.tipo_codigo)]
    _schema(ext, modulo)
    modulo.validar(ext, doc.ano_calendario)
    for nome, c in ext.campos.items():
        if c.confianca < LIMIAR_CONFIANCA:
            ext.revisar(f"{nome}: confiança abaixo de {LIMIAR_CONFIANCA}")
    return ext


def _extrair(doc: DocumentoEntrada, fallback: Fallback | None) -> Extracao:
    if any(resta_cpf_em_claro(p.texto) for p in doc.paginas):
        ext = Extracao(doc.id, None, metodo="nenhum")
        ext.revisar("CPF em claro ou com dígito verificador inválido no documento")
        return ext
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


def extrair(doc: DocumentoEntrada, *, fallback: Fallback | None = None) -> Extracao:
    try:
        return _extrair(doc, fallback)
    except Exception:
        ext = Extracao(doc.id, None, metodo="nenhum")
        ext.revisar("erro inesperado na leitura do documento")
        return ext
