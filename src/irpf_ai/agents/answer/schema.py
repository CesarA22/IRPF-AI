"""O que o agente de respostas enxerga do grafo: labels, chave estável e propriedades citáveis.

Fontes: ADR 0001 (labels, chaves e tipos) e o contrato do Grafo 2 combinado com o Garimpo
(ADR 0003, #11). É também a base da whitelist do Text2Cypher (ADR 0002, seção 5b). Labels
internos (`:SchemaMigration`, `:CargaControle`) ficam de fora de propósito.

A ref de um nó é `"<Label>:<valor da chave>"` (ADR 0002, seção 3). A chave pode conter `:`
(URNs), então só o primeiro `:` separa o label.
"""

from dataclasses import dataclass
from typing import Literal

Grafo = Literal["normativo", "contribuinte"]
# Tipo declarado de cada propriedade citável. A camada 1 (#14) usa para normalizar e comparar.
TipoProp = Literal[
    "texto", "codigo", "inteiro", "ano", "data", "dinheiro", "quantidade", "percentual",
    "booleano", "lista_texto",
]  # fmt: skip


@dataclass(frozen=True, slots=True)
class Rotulo:
    nome: str
    grafo: Grafo
    chave: str
    propriedades: dict[str, TipoProp]

    @property
    def chave_inteira(self) -> bool:
        return self.propriedades[self.chave] == "inteiro"


def _n(label: str, chave: str, /, **props: TipoProp) -> Rotulo:
    return Rotulo(label, "normativo", chave, props)


def _c(label: str, chave: str, /, **props: TipoProp) -> Rotulo:
    return Rotulo(label, "contribuinte", chave, props)


_VIGENCIA: dict[str, TipoProp] = {"ano_inicio": "ano", "ano_fim": "ano"}

ROTULOS: dict[str, Rotulo] = {
    r.nome: r
    for r in (
        # Grafo 1: todo nó tem também `status` e `origem` (lidos pelo resolvedor, não daqui).
        _n("SecaoDeclaracao", "numero", numero="inteiro", nome="texto", descricao="texto",
           em_escopo="booleano"),
        _n("TipoDocumento", "codigo", codigo="codigo", nome="texto", descricao="texto",
           campos_essenciais="lista_texto"),
        _n("TipoItem", "codigo", codigo="codigo", nome="texto", natureza="codigo",
           descricao="texto"),
        _n("Verificacao", "codigo", codigo="codigo", nome="texto", tipo="codigo", regra="texto",
           fontes_confrontadas="texto", **_VIGENCIA),
        _n("Fonte", "id", id="codigo", titulo="texto", tipo="codigo", autoridade="inteiro",
           situacao="codigo", versao="texto"),
        _n("Dispositivo", "id", id="codigo", referencia="texto", numero="codigo",
           hierarquia="lista_texto", texto="texto", **_VIGENCIA),
        _n("Interpretacao", "id", id="codigo", referencia="texto", texto="texto", **_VIGENCIA),
        _n("Trecho", "id", id="codigo", texto="texto"),
        # Grafo 2 (sintético ou anonimizado). Sem ciclo de aprovação: status de citação é None.
        _c("Dossie", "id", id="codigo", exercicio="ano", ano_calendario="ano"),
        _c("PessoaFisica", "id_pseudonimo", id_pseudonimo="codigo", rotulo="texto"),
        _c("PessoaJuridica", "cnpj", cnpj="codigo", nome="texto"),
        _c("Documento", "hash", hash="codigo", tipo_codigo="codigo", ano_calendario="ano"),
        _c("ItemPatrimonial", "id", id="codigo", tipo_codigo="codigo", natureza="codigo",
           identificador="texto", pais="codigo"),
        _c("Saldo", "id", id="codigo", data="data", valor="dinheiro", moeda="codigo",
           quantidade="quantidade", base="codigo", fonte_dado="codigo"),
        _c("Movimento", "id", id="codigo", data="data", tipo="codigo", valor="dinheiro",
           quantidade="quantidade", moeda="codigo"),
        _c("FatoFiscal", "id", id="codigo", natureza="codigo", codigo="codigo",
           periodo="codigo", valor="dinheiro", imposto="dinheiro", data_pagamento="data",
           reembolso="dinheiro", fonte_dado="codigo"),
        _c("Apontamento", "id", id="codigo", verificacao_codigo="codigo", situacao="codigo",
           explicacao="texto"),
    )
}  # fmt: skip

CONSULTA = "Consulta"
"""Label das refs de resultado de consulta (`Consulta:<n>`): item de contexto, não nó."""


class RefInvalidaError(ValueError):
    """Ref fora do formato `Label:chave` ou com label fora do esquema do agente."""


def make_ref(label: str, chave: object) -> str:
    if label != CONSULTA and label not in ROTULOS:
        msg = f"label fora do esquema do agente: {label!r}"
        raise RefInvalidaError(msg)
    texto = str(chave)
    if not texto:
        msg = "chave vazia"
        raise RefInvalidaError(msg)
    return f"{label}:{texto}"


def parse_ref(ref: str) -> tuple[str, str | int]:
    """Separa `Label:chave`. Chave inteira (`SecaoDeclaracao`, `Consulta`) vira `int`."""
    label, sep, chave = ref.partition(":")
    if not sep or not chave:
        msg = f"ref fora do formato Label:chave: {ref!r}"
        raise RefInvalidaError(msg)
    if label == CONSULTA or (label in ROTULOS and ROTULOS[label].chave_inteira):
        if not chave.isdigit():
            msg = f"chave de {label} precisa ser inteira: {ref!r}"
            raise RefInvalidaError(msg)
        return label, int(chave)
    if label not in ROTULOS:
        msg = f"label fora do esquema do agente: {ref!r}"
        raise RefInvalidaError(msg)
    return label, chave
