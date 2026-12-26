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

from irpf_ai.agents.extrator import (
    ata_lucros,
    darf,
    ecac_darfs,
    ecac_fontes,
    informe_financeiro,
    informe_pj,
    recibo,
)
from irpf_ai.agents.extrator.leitura import Linha, linhas
from irpf_ai.agents.extrator.modelos import (
    LIMIAR_CONFIANCA,
    DocumentoEntrada,
    Extracao,
    TipoExtraido,
)
from irpf_ai.core.security import resta_cpf_em_claro

# Ordem de reconhecimento pelo título: do mais específico ao mais genérico ("RECIBO").
# As consultas do e-CAC vêm antes do DARF: o cabeçalho da relação também diz "DARF". A ata vem
# depois do recibo: um recibo de lucros cita a ata que os aprovou.
ORDEM: tuple[ModuleType, ...] = (
    informe_pj, informe_financeiro, ecac_fontes, ecac_darfs, darf, recibo, ata_lucros,
)  # fmt: skip
TIPOS: dict[str, ModuleType] = {m.TIPO: m for m in ORDEM}
Fallback = Callable[[DocumentoEntrada], Extracao | None]


def identificar(ls: list[Linha]) -> ModuleType | None:
    """Pelo título, nas primeiras linhas, na ``ORDEM`` (do mais específico ao genérico). Onde o
    título não basta ("ATA"), o ``do_tipo`` do módulo confere o resto do texto."""
    cabecalho = " ".join(linha.chave for linha in ls[:15])
    for modulo in ORDEM:
        do_tipo = getattr(modulo, "do_tipo", None)
        if modulo.TITULO.search(cabecalho) and (do_tipo is None or do_tipo(ls)):
            return modulo
    return None


def _publicavel(nome: str, modulo: ModuleType) -> str:
    """Só nomes do schema, ou o rótulo fixo de um campo dinâmico do tipo (``publico``), vão
    para os motivos: a chave de uma proposta pode trazer qualquer coisa (até um identificador)."""
    if nome in modulo.Esquema.model_fields:
        return nome
    publico = getattr(modulo, "publico", None)
    return (publico(nome) if publico else None) or "campo extra"


def _schema(ext: Extracao, modulo: ModuleType) -> None:
    try:
        modulo.Esquema.model_validate({n: c.valor for n, c in ext.campos.items()})
    except ValidationError as erro:
        for e in erro.errors(include_input=False, include_url=False):
            nome = str(e["loc"][0]) if e["loc"] else "documento"
            rotulo = _publicavel(nome, modulo)
            if e["type"] == "missing":
                ext.revisar(f"campo obrigatório ausente: {rotulo}")
            elif e["type"] == "extra_forbidden":
                ext.revisar("campo extra fora do schema do tipo")
            elif e["type"] == "greater_than_equal":
                ext.revisar(f"{rotulo}: valor negativo")
            else:
                ext.revisar(f"{rotulo}: tipo ou formato inválido")
            ext.campos.pop(nome, None)  # o conteúdo inválido não segue adiante


def _conferir(ext: Extracao, doc: DocumentoEntrada) -> Extracao:
    modulo = TIPOS[cast(str, ext.tipo_codigo)]
    for nome, c in list(ext.campos.items()):  # trecho, valor ou chave com CPF: fora
        if any(resta_cpf_em_claro(x) for x in (c.trecho, str(c.valor), nome)):
            ext.campos.pop(nome)
            ext.revisar(f"{_publicavel(nome, modulo)}: CPF em claro no trecho ou no valor")
    _schema(ext, modulo)
    modulo.validar(ext, doc.ano_calendario)
    for nome, c in ext.campos.items():
        if c.confianca < LIMIAR_CONFIANCA:
            ext.revisar(f"{_publicavel(nome, modulo)}: confiança abaixo de {LIMIAR_CONFIANCA}")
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
