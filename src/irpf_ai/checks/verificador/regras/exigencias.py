"""Completude por exigência de documento do Grafo 1 (`EXIGE`), comum à V02 e à V04 (#132).

A consulta de cada regra decide quais itens e quais exigências entram (``particao``) e devolve
uma linha por (item, grupo, tipo de documento exigido), com ``item``, ``ano`` (do dossiê),
``tipo_item``, ``status_ti``, ``grupo``, ``condicao``, ``status_e``, ``tipo_documento``,
``status_td`` e ``documentos`` (``[{hash, ano}]`` dos que ``REFERE_SE_A`` o item, ``INTEGRA``
o dossiê e são do tipo). Opcionais: ``status_ancora`` (status dos vínculos que põem o tipo do
item na verificação), ``ancora`` (os mesmos vínculos com identidade: ``[{tipo_documento,
exige}]``; o achado cita o ``TipoDocumento`` e leva o ``EXIGE`` em ``vinculos``, e o motor
confere o nó e o ``CONFRONTA`` dele) e ``movimentos`` (``[{id, tipo}]`` do ano, para as
condições). O que se
aponta é decidido aqui, igual para as duas:

- **Grupo atendido:** algum documento de um tipo do grupo, do ano-calendário do dossiê.
- **Exigência condicional:** só conta se a condição ocorreu, pelos movimentos do ano
  (``condicoes``: texto do seed → tipos de movimento); o movimento que a aciona é citado.
- Um achado por item: ``pendente`` quando falta um grupo exigido; ``inconclusivo`` quando o
  grupo só tem documento de outro ano (o período é da V11: uma causa não vira duas
  pendências) ou sem ano, e quando o dossiê não tem ano-calendário.
- ``status_grafo1``: o do TipoItem, o da âncora e o das exigências e tipos dos grupos citados.
  Elementos só propostos entram, e o motor os sinaliza; rejeitados a consulta deixa de fora.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from irpf_ai.checks.verificador.contrato import Achado, StatusGrafo1, Vinculo

Condicoes = Mapping[str, frozenset[str]]


@dataclass
class Grupo:
    condicao: str | None
    tipos: list[str] = field(default_factory=list)
    do_ano: list[str] = field(default_factory=list)  # hashes de documento do ano
    de_outro_ano: list[str] = field(default_factory=list)  # ano comprovadamente outro
    sem_ano: list[str] = field(default_factory=list)  # documento sem ano-calendário
    status: set[str] = field(default_factory=set)  # das exigências e tipos do grupo
    exige: list[tuple[str, str]] = field(default_factory=list)  # (tipo de documento, status)


@dataclass
class Item:
    tipo_item: str
    ano: int | None
    movimentos: tuple[tuple[str, str], ...]  # (id, tipo) do ano-calendário
    grupos: dict[str, Grupo] = field(default_factory=dict)
    status: set[str] = field(default_factory=set)  # do TipoItem e da âncora da partição
    ancora: dict[str, str] = field(default_factory=dict)  # TipoDocumento da âncora -> EXIGE


def agrupar(linhas: Iterable[Any]) -> dict[str, Item]:
    """As linhas da consulta, por item e grupo."""
    itens: dict[str, Item] = {}
    for r in linhas:
        movimentos = tuple((str(m["id"]), str(m["tipo"])) for m in r.get("movimentos") or ())
        ano = r["ano"] if isinstance(r["ano"], int) else None
        item = itens.setdefault(str(r["item"]), Item(str(r["tipo_item"]), ano, movimentos))
        grupo = item.grupos.setdefault(str(r["grupo"]), Grupo(r["condicao"]))
        grupo.tipos.append(str(r["tipo_documento"]))
        grupo.status |= {r["status_e"], r["status_td"]}
        grupo.exige.append((str(r["tipo_documento"]), str(r["status_e"])))
        for doc in r["documentos"]:
            ano_doc = doc["ano"] if isinstance(doc["ano"], int) else None
            if ano_doc is None:
                grupo.sem_ano.append(str(doc["hash"]))
            elif ano_doc == item.ano:
                grupo.do_ano.append(str(doc["hash"]))
            else:
                grupo.de_outro_ano.append(str(doc["hash"]))
        item.status |= {r["status_ti"], *(r.get("status_ancora") or ())}
        for a in r.get("ancora") or ():
            item.ancora[str(a["tipo_documento"])] = str(a["exige"])
    return itens


def _gatilhos(grupo: Grupo, item: Item, condicoes: Condicoes) -> list[str]:
    """Os movimentos do ano que fazem a condição do grupo ocorrer (vazio se não ocorre)."""
    if grupo.condicao is None:
        return []
    tipos = condicoes.get(grupo.condicao, frozenset())
    return [mid for mid, tipo in item.movimentos if tipo in tipos]


def _exigido(grupo: Grupo, item: Item, condicoes: Condicoes) -> bool:
    return grupo.condicao is None or bool(_gatilhos(grupo, item, condicoes))


def _vinculos(item: Item, grupos: Iterable[Grupo]) -> tuple[Vinculo, ...]:
    """Os EXIGE dos grupos citados e os da âncora, com as pontas e o status (sem repetição)."""
    exigencias = [*(e for g in grupos for e in g.exige), *item.ancora.items()]
    vistos = {(t, s if s in ("aprovado", "rejeitado") else "proposto") for t, s in exigencias}
    return tuple(
        Vinculo(relacao="EXIGE", de=f"TipoItem:{item.tipo_item}", para=f"TipoDocumento:{t}",
                status=s)  # type: ignore[arg-type]
        for t, s in sorted(vistos)
    )  # fmt: skip


def _refs_da_ancora(item: Item) -> tuple[str, ...]:
    """Os TipoDocumento da âncora, citados para o motor conferir o nó e o CONFRONTA deles."""
    return tuple(f"TipoDocumento:{t}" for t in sorted(item.ancora))


def _status(status: set[str]) -> tuple[StatusGrafo1, ...]:
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in status)


def achado(verificacao: str, item_id: str, item: Item, condicoes: Condicoes) -> Achado | None:
    """O achado da verificação sobre um item, ou nada se todo grupo exigido está atendido."""
    alvo = f"ItemPatrimonial:{item_id}"
    if item.ano is None:  # sem o ano do dossiê não há como saber o que é do ano
        return Achado(
            verificacao=verificacao,
            alvo=alvo,
            situacao="inconclusivo",
            motivo="dossiê sem ano-calendário: a completude do ano não pode ser conferida",
            explicacao=f"Item {item.tipo_item}: o dossiê não tem ano-calendário.",
            refs=(f"TipoItem:{item.tipo_item}", *_refs_da_ancora(item)),
            status_grafo1=_status(item.status),
            vinculos=_vinculos(item, ()),
        )
    faltam: list[tuple[str, Grupo]] = []
    sem_certeza: list[tuple[str, Grupo]] = []  # só documento sem ano ou de outro ano
    for nome, grupo in sorted(item.grupos.items()):
        if not _exigido(grupo, item, condicoes) or grupo.do_ano:
            continue
        incerto = grupo.de_outro_ano or grupo.sem_ano
        (sem_certeza if incerto else faltam).append((nome, grupo))
    if not faltam and not sem_certeza:
        return None
    documentos = sorted(
        {
            f"Documento:{h}"
            for g in item.grupos.values()
            for h in (*g.do_ano, *g.de_outro_ano, *g.sem_ano)
        }
    )
    citados = faltam or sem_certeza
    gatilhos = sorted({mid for _, g in citados for mid in _gatilhos(g, item, condicoes)})
    refs = (
        f"TipoItem:{item.tipo_item}",
        *sorted(
            {f"TipoDocumento:{t}" for _, g in citados for t in g.tipos} | set(_refs_da_ancora(item))
        ),
        *(f"Movimento:{mid}" for mid in gatilhos),
    )
    status = item.status.union(*(g.status for _, g in citados))
    comum: dict[str, Any] = {
        "verificacao": verificacao,
        "alvo": alvo,
        "documentos": tuple(documentos),
        "refs": refs,
        "status_grafo1": _status(status),
        "vinculos": _vinculos(item, (g for _, g in citados)),
    }
    if faltam:
        partes = []
        for nome, grupo in faltam:
            texto = f"grupo {nome}: um de {', '.join(sorted(grupo.tipos))}"
            if grupo.condicao is not None:
                texto += f" (exigido porque {grupo.condicao}: movimento do ano citado)"
            partes.append(texto)
        explicacao = (
            f"Item {item.tipo_item} do dossiê sem documento do ano-calendário {item.ano} para "
            + "; ".join(partes)
            + "."
        )
        return Achado(situacao="pendente", explicacao=explicacao, **comum)
    tipos = ", ".join(sorted({t for _, g in sem_certeza for t in g.tipos}))
    outro = any(g.de_outro_ano for _, g in sem_certeza)
    sem_ano = any(g.sem_ano for _, g in sem_certeza)
    if outro and sem_ano:
        return Achado(
            situacao="inconclusivo",
            motivo=(
                "documento do tipo exigido de outro ano-calendário ou sem ano: o período é da"
                " V11 e o ano ausente impede a conferência"
            ),
            explicacao=(
                f"Item {item.tipo_item}: há documento de {tipos}, mas de outro ano-calendário"
                f" que não {item.ano} ou sem ano-calendário. A V11 aponta o período."
            ),
            **comum,
        )
    if outro:
        return Achado(
            situacao="inconclusivo",
            motivo="documento do tipo exigido só com outro ano-calendário: o período é da V11",
            explicacao=(
                f"Item {item.tipo_item}: há documento de {tipos}, mas de outro ano-calendário"
                f" que não {item.ano}. A V11 aponta o período."
            ),
            **comum,
        )
    return Achado(
        situacao="inconclusivo",
        motivo="documento do tipo exigido sem ano-calendário: não dá para saber se é do ano",
        explicacao=f"Item {item.tipo_item}: há documento de {tipos}, mas sem ano-calendário.",
        **comum,
    )


def achados(
    verificacao: str, linhas: Iterable[Any], condicoes: Condicoes | None = None
) -> list[Achado]:
    """Os achados de completude da verificação, um por item, em ordem de item."""
    saida = []
    for item_id, item in sorted(agrupar(linhas).items()):
        resultado = achado(verificacao, item_id, item, condicoes or {})
        if resultado is not None:
            saida.append(resultado)
    return saida


__all__ = ["Condicoes", "Grupo", "Item", "achado", "achados", "agrupar"]
