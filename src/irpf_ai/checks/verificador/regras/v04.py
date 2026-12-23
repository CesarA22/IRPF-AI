"""V04: participações e ativos em custódia sem suporte (#132).

"Toda participação societária e todo ativo em custódia da declaração anterior precisa de
balanço ou posição de custódia em 31/12." A regra lê do Grafo 1, sem tipo fixo no código:

- **Itens da V04:** os do dossiê (``ITEM_DO_DOSSIE``) dos ``TipoItem`` da V04
  (``particao.TIPOS_DA_V04``): os que EXIGEM, sem condição, algum ``TipoDocumento`` que a V04
  CONFRONTA, fora a declaração anterior. Hoje, participação societária e ações em custódia.
  A V02 fica com os demais tipos (partição combinada com o Forja).
- **Exigências avaliadas:** todas as incondicionais desses tipos (o informe financeiro das
  ações inclusive) e as condicionais cuja condição a V04 sabe avaliar (``CONDICOES``): a
  alteração societária no ano (aumento de capital, cessão de quotas), que exige o ato
  societário. A ata de lucros é da V14.
- **Condição:** avaliada em código pelos ``Movimento`` do item no ano-calendário do dossiê.
- **Grupo atendido:** algum documento de um tipo do grupo, ``REFERE_SE_A`` o item, ``INTEGRA``
  o dossiê e é do ano-calendário dele.

Um achado por item: ``pendente`` quando falta um grupo; ``inconclusivo`` quando o único
documento do grupo é de outro ano (é a V11 que aponta o período, uma causa só não vira duas
pendências). Elementos do Grafo 1 só propostos entram, com o status em ``status_grafo1``: o
motor os sinaliza. Rejeitados ficam fora.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.escopo import ITEM_DO_DOSSIE
from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, StatusGrafo1, registrar
from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR, TIPOS_DA_V04

# Condição da exigência (texto do seed, ``EXIGE.condicao``) → tipos de Movimento que a fazem
# ocorrer no ano. Só as que a V04 avalia; as outras são de outras verificações.
CONDICOES: dict[str, frozenset[str]] = {
    "houve alteração societária no ano": frozenset({"aumento_capital", "cessao_quotas"}),
}

CONSULTA: LiteralString = (
    """
MATCH (d:Dossie:Contribuinte {id: $dossie})
WITH d, """
    + TIPOS_DA_V04
    + """ AS tipos
MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
WHERE i.tipo_codigo IN tipos AND """
    + ITEM_DO_DOSSIE
    + """
MATCH (ti:TipoItem:Normativo {codigo: i.tipo_codigo})-[e:EXIGE]->(td:TipoDocumento:Normativo)
WHERE coalesce(e.status, 'proposto') <> 'rejeitado'
  AND coalesce(ti.status, 'proposto') <> 'rejeitado'
  AND coalesce(td.status, 'proposto') <> 'rejeitado'
  AND (e.condicao IS NULL OR e.condicao IN $condicoes)
RETURN DISTINCT i.id AS item, d.ano_calendario AS ano,
  ti.codigo AS tipo_item, coalesce(ti.status, 'proposto') AS status_ti,
  COLLECT {
    // os vínculos que põem o tipo do item na V04 (a âncora da partição)
    MATCH (va:Verificacao:Normativo {codigo: 'V04'})-[ca:CONFRONTA]->(tda:TipoDocumento:Normativo)
          <-[xa:EXIGE]-(ti)
    WHERE xa.condicao IS NULL AND tda.codigo <> $declaracao_anterior
      AND coalesce(va.status, 'proposto') <> 'rejeitado'
      AND coalesce(ca.status, 'proposto') <> 'rejeitado'
      AND coalesce(tda.status, 'proposto') <> 'rejeitado'
      AND coalesce(xa.status, 'proposto') <> 'rejeitado'
    UNWIND [coalesce(ca.status, 'proposto'), coalesce(tda.status, 'proposto'),
            coalesce(xa.status, 'proposto')] AS st
    RETURN DISTINCT st
  } AS status_ancora,
  e.grupo AS grupo, e.condicao AS condicao, coalesce(e.status, 'proposto') AS status_e,
  td.codigo AS tipo_documento, coalesce(td.status, 'proposto') AS status_td,
  COLLECT {
    MATCH (i)<-[:REFERE_SE_A]-(doc:Documento)-[:INTEGRA]->(d)
    WHERE doc.tipo_codigo = td.codigo
    RETURN {hash: doc.hash, ano: doc.ano_calendario} AS documento
  } AS documentos,
  COLLECT {
    MATCH (i)-[:TEM_MOVIMENTO]->(m:Movimento)
    WHERE m.data IS NOT NULL AND d.ano_calendario IS NOT NULL
      AND date(m.data).year = d.ano_calendario
    RETURN {id: m.id, tipo: m.tipo} AS movimento ORDER BY movimento.id
  } AS movimentos
ORDER BY item, grupo, tipo_documento
"""
)


@dataclass
class _Grupo:
    condicao: str | None
    tipos: list[str] = field(default_factory=list)
    do_ano: list[str] = field(default_factory=list)  # hashes de documento do ano
    de_outro_ano: list[str] = field(default_factory=list)  # ano comprovadamente outro
    sem_ano: list[str] = field(default_factory=list)  # documento sem ano-calendário
    status: set[str] = field(default_factory=set)  # das exigências e tipos do grupo


@dataclass
class _Item:
    tipo_item: str
    ano: int | None
    movimentos: tuple[tuple[str, str], ...]  # (id, tipo) do ano-calendário
    grupos: dict[str, _Grupo] = field(default_factory=dict)
    status: set[str] = field(default_factory=set)  # do TipoItem e da âncora da partição


def _agrupar(linhas: list[Any]) -> dict[str, _Item]:
    itens: dict[str, _Item] = {}
    for r in linhas:
        movimentos = tuple((str(m["id"]), str(m["tipo"])) for m in r["movimentos"])
        ano = r["ano"] if isinstance(r["ano"], int) else None
        item = itens.setdefault(str(r["item"]), _Item(str(r["tipo_item"]), ano, movimentos))
        grupo = item.grupos.setdefault(str(r["grupo"]), _Grupo(r["condicao"]))
        grupo.tipos.append(str(r["tipo_documento"]))
        grupo.status |= {r["status_e"], r["status_td"]}
        for doc in r["documentos"]:
            ano_doc = doc["ano"] if isinstance(doc["ano"], int) else None
            if ano_doc is None:
                grupo.sem_ano.append(str(doc["hash"]))
            elif ano_doc == item.ano:
                grupo.do_ano.append(str(doc["hash"]))
            else:
                grupo.de_outro_ano.append(str(doc["hash"]))
        item.status |= {r["status_ti"], *r["status_ancora"]}
    return itens


def _gatilhos(grupo: _Grupo, item: _Item) -> list[str]:
    """Os movimentos do ano que fazem a condição do grupo ocorrer (vazio se não ocorre)."""
    if grupo.condicao is None:
        return []
    return [mid for mid, tipo in item.movimentos if tipo in CONDICOES[grupo.condicao]]


def _exigido(grupo: _Grupo, item: _Item) -> bool:
    return grupo.condicao is None or bool(_gatilhos(grupo, item))


def _status(status: set[str]) -> tuple[StatusGrafo1, ...]:
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in status)


def _achado(item_id: str, item: _Item) -> Achado | None:
    alvo = f"ItemPatrimonial:{item_id}"
    if item.ano is None:  # sem o ano do dossiê não há como saber o que é do ano
        return Achado(
            verificacao="V04",
            alvo=alvo,
            situacao="inconclusivo",
            motivo="dossiê sem ano-calendário: a completude do ano não pode ser conferida",
            explicacao=f"Item {item.tipo_item}: o dossiê não tem ano-calendário.",
            refs=(f"TipoItem:{item.tipo_item}",),
            status_grafo1=_status(item.status),
        )
    faltam: list[tuple[str, _Grupo]] = []
    sem_certeza: list[tuple[str, _Grupo]] = []  # só documento sem ano ou de outro ano
    for nome, grupo in sorted(item.grupos.items()):
        if not _exigido(grupo, item) or grupo.do_ano:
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
    gatilhos = sorted({mid for _, g in citados for mid in _gatilhos(g, item)})
    refs = (
        f"TipoItem:{item.tipo_item}",
        *sorted({f"TipoDocumento:{t}" for _, g in citados for t in g.tipos}),
        *(f"Movimento:{mid}" for mid in gatilhos),
    )
    status = item.status.union(*(g.status for _, g in citados))
    comum: dict[str, Any] = {
        "verificacao": "V04",
        "alvo": alvo,
        "documentos": tuple(documentos),
        "refs": refs,
        "status_grafo1": _status(status),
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


@registrar
class V04:
    codigo: ClassVar[str] = "V04"
    versao: ClassVar[str] = "v04-0.2"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {
                "dossie": dossie,
                "declaracao_anterior": DECLARACAO_ANTERIOR,
                "condicoes": sorted(CONDICOES),
            },
            timeout_s=10.0,
        )
        achados = []
        for item_id, item in sorted(_agrupar(linhas).items()):
            achado = _achado(item_id, item)
            if achado is not None:
                achados.append(achado)
        return achados


__all__ = ["CONDICOES", "CONSULTA", "V04"]
