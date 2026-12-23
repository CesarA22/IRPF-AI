"""Saldos do informe financeiro → ``Saldo`` no Grafo 2 (#91 parte 3c, ADR 0009 item 9).

Casamento ESTRITO e em código, combinado com o Sinapse. O saldo de um produto liga ao
``ItemPatrimonial`` (``TEM_SALDO``, e o informe ``REFERE_SE_A`` o item, que é o que a V02 lê)
só quando EXATAMENTE UM item ativo dos membros do dossiê:
- traz no ``identificador`` um CNPJ igual ao da instituição do informe (CNPJ escrito como
  CNPJ, com ou sem pontuação, nunca uma sequência de dígitos solta); e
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

# Itens ativos dos membros do dossiê que o documento INTEGRA (titular e dependentes).
ITENS_DO_DOSSIE: LiteralString = """
MATCH (:Documento {hash: $hash})-[:INTEGRA]->(d:Dossie)
MATCH (p:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(d)
MATCH (p)-[:POSSUI]->(i:ItemPatrimonial)
WHERE coalesce(i.natureza, 'ativo') = 'ativo'
RETURN DISTINCT i.id AS id, i.identificador AS identificador, i.tipo_codigo AS tipo_codigo,
       i.grupo_receita AS grupo_receita, i.codigo_receita AS codigo_receita
"""

_CNPJ = re.compile(r"(?<!\d)(\d{2})\.?(\d{3})\.?(\d{3})/?(\d{4})-?(\d{2})(?!\d)")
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


def produto(chave: str) -> _Produto | None:
    """Produto conhecido pela chave do informe; fundo pelo prefixo. Desconhecido: ``None``
    (fica sem casamento, nunca com um palpite)."""
    if chave in PRODUTOS:
        return PRODUTOS[chave]
    return _FUNDO if chave == "fundo" or chave.startswith("fundo_") else None


def cnpjs(texto: str) -> set[str]:
    return {"".join(m.groups()) for m in _CNPJ.finditer(texto)}


def compativel(item: ItemDoDossie, p: _Produto) -> bool:
    if item.grupo_receita:
        return any(
            item.grupo_receita == g and c in (None, item.codigo_receita) for g, c in p.codigos
        )
    return item.tipo_codigo == TIPO_CONTA  # sem grupo da Receita: só o tipo de conta


@dataclass(frozen=True)
class SaldoLido:
    produto: str
    coluna: str  # anterior | atual
    data: str  # AAAA-12-31
    valor: Decimal
    base: str | None  # None: produto desconhecido
    item: str | None  # id do ItemPatrimonial casado, ou None
    casamento: str  # item | sem_item | ambiguo | produto_desconhecido
    campos: tuple[str, ...]  # o campo do saldo e o CNPJ da instituição (proveniência)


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
    produtos = sorted({n.split(":")[1] for n in ext.campos if n.startswith("saldo:")})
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
            valor = ext.valor(nome)
            if not isinstance(valor, Decimal):
                continue
            saida.append(
                SaldoLido(
                    produto=chave,
                    coluna=coluna,
                    data=data,
                    valor=valor,
                    base=p.base if p else None,
                    item=item,
                    casamento=casamento,
                    campos=(nome, "fonte_cnpj"),
                )
            )
    return saida
