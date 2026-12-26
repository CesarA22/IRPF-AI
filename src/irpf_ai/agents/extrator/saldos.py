"""Saldos do informe financeiro → ``Saldo`` no Grafo 2 (#91 parte 3c, ADR 0009 item 9).

Casamento ESTRITO e em código, combinado com o Sinapse. O saldo de um produto liga ao
``ItemPatrimonial`` (``TEM_SALDO``, e o informe ``REFERE_SE_A`` o item, que é o que a V02 lê)
só quando EXATAMENTE UM item ativo do BENEFICIÁRIO do informe (o membro do dossiê já
comprovado; nunca o bem de outro membro, ``ITENS_DO_BENEFICIARIO``):
- traz no ``identificador`` um CNPJ igual ao da instituição do informe, escrito como CNPJ:
  com a pontuação completa, ou depois do rótulo "CNPJ" (14 dígitos soltos não contam); e
- tem produto compatível: o grupo e o código da Receita do bem, ou, sem eles, o tipo de item.
Dois produtos do mesmo informe no mesmo item também ficam sem casamento: o item da
declaração junta os dois e um saldo de cada não se compara com o total.

Sem casamento único, o saldo fica como dado do documento: ``Saldo`` com ``EXTRAIDO_DE`` e
sem ``TEM_SALDO``. Nunca nasce item novo, que duplicaria o da declaração e inflaria a
contagem de ativos (a complexidade só lê o saldo da declaração).

Dois ``Saldo`` por produto (31/12 anterior e atual), ``fonte_dado = 'documento'``, sempre
separados do saldo da declaração. A ``base`` vem do produto: conta, poupança e renda fixa
usam ``custo``; fundos usam ``mercado``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, LiteralString

from irpf_ai.agents.extrator import informe_financeiro
from irpf_ai.agents.extrator.modelos import Extracao

# Itens ativos do BENEFICIÁRIO do informe (o pseudônimo já comprovado como membro do dossiê
# que o documento INTEGRA). O bem de outro membro nunca recebe o saldo: o informe do
# dependente não atualiza a conta do titular.
ITENS_DO_BENEFICIARIO: LiteralString = """
MATCH (:Documento {hash: $hash})-[:INTEGRA]->(d:Dossie)
MATCH (p:PessoaFisica {id_pseudonimo: $beneficiario})-[:TITULAR_DE|DEPENDENTE_EM]->(d)
MATCH (p)-[:POSSUI]->(i:ItemPatrimonial)
WHERE coalesce(i.natureza, 'ativo') = 'ativo'
RETURN DISTINCT i.id AS id, i.identificador AS identificador, i.tipo_codigo AS tipo_codigo,
       i.grupo_receita AS grupo_receita, i.codigo_receita AS codigo_receita
"""

# CNPJ escrito como CNPJ: com a pontuação completa em qualquer lugar, ou depois do rótulo
# "CNPJ" (com ou sem pontuação). 14 dígitos soltos ("conta 11222333000181") não contam.
_CNPJ_FORMATADO = re.compile(r"(?<!\d)\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)")
_CNPJ_ROTULADO = re.compile(
    r"\bCNPJ\W{0,5}(\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2})(?!\d)", re.IGNORECASE
)
TIPO_CONTA = "TI-CONTA-APLICACAO"


@dataclass(frozen=True)
class ItemDoDossie:
    id: str
    identificador: str
    tipo_codigo: str | None = None
    grupo_receita: str | None = None
    codigo_receita: str | None = None


@dataclass(frozen=True)
class _Produto:
    base: str
    codigos: frozenset[tuple[str, str | None]]  # (grupo, código); código None: o grupo todo


def _p(base: str, *codigos: tuple[str, str | None]) -> _Produto:
    return _Produto(base, frozenset(codigos))


_RENDA_FIXA = ("04", "02")  # títulos sujeitos à tributação: CDB, RDB, Tesouro Direto
_ISENTOS = ("04", "03")  # LCI, LCA, CRI, CRA
PRODUTOS: dict[str, _Produto] = {
    "conta_corrente": _p("custo", ("06", "01")),
    "conta_pagamento": _p("custo", ("06", "01")),
    "poupanca": _p("custo", ("04", "01")),
    "cdb": _p("custo", _RENDA_FIXA),
    "rdb": _p("custo", _RENDA_FIXA),
    "tesouro_direto": _p("custo", _RENDA_FIXA),
    "lci": _p("custo", _ISENTOS),
    "lca": _p("custo", _ISENTOS),
    "cri": _p("custo", _ISENTOS),
    "cra": _p("custo", _ISENTOS),
}
_FUNDO = _p("mercado", ("07", None))
# Fundos com nome público fixo. Outro rótulo de fundo, ou de produto, é texto livre da linha
# (pode trazer nome): nunca vai para o grafo, vira um código opaco pela ordem no documento.
FUNDOS = frozenset(
    {"fundo_di", "fundo_renda_fixa", "fundo_acoes", "fundo_multimercado", "fundo_cambial",
     "fundo_imobiliario"}
)  # fmt: skip


def produto(chave: str) -> _Produto | None:
    """Produto conhecido pela chave do informe; fundo pelo prefixo. Desconhecido: ``None``
    (fica sem casamento, nunca com um palpite)."""
    if chave in PRODUTOS:
        return PRODUTOS[chave]
    return _FUNDO if chave == "fundo" or chave.startswith("fundo_") else None


def codigos_publicos(chaves: list[str]) -> dict[str, str]:
    """Chave do informe → código que vai para o grafo: o próprio, se é produto ou fundo de
    nome público fixo; senão ``fundo-N`` ou ``outro-N``, pela ordem no documento (estável na
    reextração do mesmo documento e sem nada do texto da linha)."""
    saida: dict[str, str] = {}
    contagem = {"fundo": 0, "outro": 0}
    for chave in chaves:
        if chave in PRODUTOS or chave in FUNDOS:
            saida[chave] = chave
            continue
        tipo = "fundo" if produto(chave) is not None else "outro"
        contagem[tipo] += 1
        saida[chave] = f"{tipo}-{contagem[tipo]}"
    return saida


def cnpjs(texto: str) -> set[str]:
    achados = {m.group(0) for m in _CNPJ_FORMATADO.finditer(texto)}
    achados |= {m.group(1) for m in _CNPJ_ROTULADO.finditer(texto)}
    return {re.sub(r"\D", "", c) for c in achados}


def compativel(item: ItemDoDossie, p: _Produto) -> bool:
    if item.grupo_receita:
        return any(
            item.grupo_receita == g and c in (None, item.codigo_receita) for g, c in p.codigos
        )
    return item.tipo_codigo == TIPO_CONTA  # sem grupo da Receita: só o tipo de conta


@dataclass(frozen=True)
class SaldoLido:
    produto: str  # código público (``codigos_publicos``), nunca o rótulo livre da linha
    coluna: str  # anterior | atual
    data: str  # AAAA-12-31
    valor: Decimal
    base: str | None  # None: produto desconhecido
    item: str | None  # id do ItemPatrimonial casado, ou None
    casamento: str  # item | sem_item | ambiguo | produto_desconhecido
    # (nome público, nome do campo na extração), o valor primeiro: o saldo, o CNPJ da
    # instituição (casamento), o ano (as datas) e o beneficiário (o dono do bem)
    campos: tuple[tuple[str, str], ...]


def itens_de(registros: list[dict[str, Any]]) -> tuple[ItemDoDossie, ...]:
    return tuple(
        ItemDoDossie(
            id=str(r["id"]),
            identificador=str(r.get("identificador") or ""),
            tipo_codigo=r.get("tipo_codigo"),
            grupo_receita=r.get("grupo_receita"),
            codigo_receita=r.get("codigo_receita"),
        )
        for r in registros
    )


def saldos(ext: Extracao, itens: tuple[ItemDoDossie, ...]) -> list[SaldoLido]:
    """Os saldos de um informe financeiro ``ok``, já casados (ou não) com os itens."""
    if ext.tipo_codigo != informe_financeiro.TIPO or ext.status != "ok":
        return []
    ano = ext.valor("ano_calendario")
    instituicao = ext.valor("fonte_cnpj")
    if not isinstance(ano, int):
        return []
    produtos = list(dict.fromkeys(n.split(":")[1] for n in ext.campos if n.startswith("saldo:")))
    codigos = codigos_publicos(produtos)
    datas = {"anterior": f"{ano - 1}-12-31", "atual": f"{ano}-12-31"}
    candidatos: dict[str, list[str]] = {}
    for chave in produtos:
        p = produto(chave)
        candidatos[chave] = [
            i.id
            for i in itens
            if p is not None
            and isinstance(instituicao, str)
            and instituicao in cnpjs(i.identificador)
            and compativel(i, p)
        ]
    # um item que casa com dois produtos do mesmo informe não casa com nenhum
    usados: dict[str, int] = {}
    for ids in candidatos.values():
        if len(ids) == 1:
            usados[ids[0]] = usados.get(ids[0], 0) + 1
    saida: list[SaldoLido] = []
    for chave in produtos:
        p = produto(chave)
        ids = candidatos[chave]
        if p is None:
            item, casamento = None, "produto_desconhecido"
        elif len(ids) == 1 and usados[ids[0]] == 1:
            item, casamento = ids[0], "item"
        else:
            item, casamento = None, "ambiguo" if ids else "sem_item"
        for coluna, data in datas.items():
            nome = f"saldo:{chave}:{coluna}"
            publico = f"saldo:{codigos[chave]}:{coluna}"
            valor = ext.valor(nome)
            if not isinstance(valor, Decimal):
                continue
            saida.append(
                SaldoLido(
                    produto=codigos[chave],
                    coluna=coluna,
                    data=data,
                    valor=valor,
                    base=p.base if p else None,
                    item=item,
                    casamento=casamento,
                    campos=(
                        (publico, nome),
                        *((c, c) for c in ("fonte_cnpj", "ano_calendario", "beneficiario")),
                    ),
                )
            )
    return saida
