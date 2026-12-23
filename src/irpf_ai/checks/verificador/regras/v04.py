"""V04: participações e ativos em custódia sem suporte (#132).

"Toda participação societária e todo ativo em custódia da declaração anterior precisa de
balanço ou posição de custódia em 31/12." A regra lê do Grafo 1, sem tipo fixo no código:

- **Itens da V04:** os do dossiê (``ITEM_DO_DOSSIE``) cujo ``TipoItem`` EXIGE, sem condição,
  algum ``TipoDocumento`` que a V04 CONFRONTA (fora a própria declaração anterior). Hoje são
  a participação societária (balanço) e as ações em custódia (posição de custódia).
- **Exigências avaliadas:** as incondicionais para os tipos do CONFRONTA da V04 e as
  condicionais cuja condição a V04 sabe avaliar (``CONDICOES``): a alteração societária no
  ano (aumento de capital, cessão de quotas), que exige o ato societário. As outras exigências
  são de outras verificações: o informe financeiro das ações é da V02 e a ata de lucros, da
  V14.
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

# Condição da exigência (texto do seed, ``EXIGE.condicao``) → tipos de Movimento que a fazem
# ocorrer no ano. Só as que a V04 avalia; as outras são de outras verificações.
CONDICOES: dict[str, frozenset[str]] = {
    "houve alteração societária no ano": frozenset({"aumento_capital", "cessao_quotas"}),
}
_DECLARACAO_ANTERIOR = "TD-DECLARACAO-ANTERIOR"

CONSULTA: LiteralString = (
    """
MATCH (d:Dossie:Contribuinte {id: $dossie})
MATCH (:Verificacao:Normativo {codigo: 'V04'})-[c:CONFRONTA]->(alvo:TipoDocumento:Normativo)
WHERE coalesce(c.status, 'proposto') <> 'rejeitado' AND alvo.codigo <> $declaracao_anterior
MATCH (tipo:TipoItem:Normativo)-[base:EXIGE]->(alvo)
WHERE base.condicao IS NULL AND coalesce(base.status, 'proposto') <> 'rejeitado'
WITH d, collect(DISTINCT alvo.codigo) AS confronta, collect(DISTINCT tipo.codigo) AS tipos,
     collect(DISTINCT coalesce(c.status, 'proposto')) AS status_confronta
MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
WHERE i.tipo_codigo IN tipos AND """
    + ITEM_DO_DOSSIE
    + """
MATCH (ti:TipoItem:Normativo {codigo: i.tipo_codigo})-[e:EXIGE]->(td:TipoDocumento:Normativo)
WHERE coalesce(e.status, 'proposto') <> 'rejeitado'
  AND coalesce(ti.status, 'proposto') <> 'rejeitado'
  AND coalesce(td.status, 'proposto') <> 'rejeitado'
  AND ((e.condicao IS NULL AND td.codigo IN confronta) OR e.condicao IN $condicoes)
RETURN DISTINCT i.id AS item, d.ano_calendario AS ano, status_confronta,
  ti.codigo AS tipo_item, coalesce(ti.status, 'proposto') AS status_ti,
  e.grupo AS grupo, e.condicao AS condicao, coalesce(e.status, 'proposto') AS status_e,
  td.codigo AS tipo_documento, coalesce(td.status, 'proposto') AS status_td,
  COLLECT {
    MATCH (i)<-[:REFERE_SE_A]-(doc:Documento)-[:INTEGRA]->(d)
    WHERE doc.tipo_codigo = td.codigo
    RETURN {hash: doc.hash, ano: doc.ano_calendario} AS documento
  } AS documentos,
  COLLECT {
    MATCH (i)-[:TEM_MOVIMENTO]->(m:Movimento)
    WHERE m.data IS NOT NULL AND date(m.data).year = d.ano_calendario
    RETURN DISTINCT m.tipo AS tipo
  } AS movimentos
ORDER BY item, grupo, tipo_documento
"""
)


@dataclass
class _Grupo:
    condicao: str | None
    tipos: list[str] = field(default_factory=list)
    do_ano: list[str] = field(default_factory=list)  # hashes de documento do ano
    de_outro_ano: list[str] = field(default_factory=list)


@dataclass
class _Item:
    tipo_item: str
    ano: int | None
    movimentos: frozenset[str]
    grupos: dict[str, _Grupo] = field(default_factory=dict)
    status: set[str] = field(default_factory=set)


def _agrupar(linhas: list[Any]) -> dict[str, _Item]:
    itens: dict[str, _Item] = {}
    for r in linhas:
        item = itens.setdefault(
            str(r["item"]),
            _Item(str(r["tipo_item"]), r["ano"], frozenset(str(t) for t in r["movimentos"])),
        )
        grupo = item.grupos.setdefault(str(r["grupo"]), _Grupo(r["condicao"]))
        grupo.tipos.append(str(r["tipo_documento"]))
        for doc in r["documentos"]:
            destino = grupo.do_ano if doc["ano"] == item.ano else grupo.de_outro_ano
            destino.append(str(doc["hash"]))
        item.status |= {r["status_ti"], r["status_e"], r["status_td"], *r["status_confronta"]}
    return itens


def _exigido(grupo: _Grupo, movimentos: frozenset[str]) -> bool:
    if grupo.condicao is None:
        return True
    return bool(CONDICOES[grupo.condicao] & movimentos)


def _status(status: set[str]) -> tuple[StatusGrafo1, ...]:
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in status)


def _achado(item_id: str, item: _Item) -> Achado | None:
    faltam: list[tuple[str, _Grupo]] = []
    outro_ano: list[tuple[str, _Grupo]] = []
    for nome, grupo in sorted(item.grupos.items()):
        if not _exigido(grupo, item.movimentos) or grupo.do_ano:
            continue
        (outro_ano if grupo.de_outro_ano else faltam).append((nome, grupo))
    if not faltam and not outro_ano:
        return None
    documentos = sorted(
        {f"Documento:{h}" for g in item.grupos.values() for h in (*g.do_ano, *g.de_outro_ano)}
    )
    citados = faltam or outro_ano
    refs = (
        f"TipoItem:{item.tipo_item}",
        *sorted({f"TipoDocumento:{t}" for _, g in citados for t in g.tipos}),
    )
    comum: dict[str, Any] = {
        "verificacao": "V04",
        "alvo": f"ItemPatrimonial:{item_id}",
        "documentos": tuple(documentos),
        "refs": refs,
        "status_grafo1": _status(item.status),
    }
    if faltam:
        partes = []
        for nome, grupo in faltam:
            texto = f"grupo {nome}: um de {', '.join(sorted(grupo.tipos))}"
            if grupo.condicao is not None:
                texto += f" (exigido porque {grupo.condicao}: movimento do ano)"
            partes.append(texto)
        explicacao = (
            f"Item {item.tipo_item} do dossiê sem documento do ano-calendário {item.ano} para "
            + "; ".join(partes)
            + "."
        )
        return Achado(situacao="pendente", explicacao=explicacao, **comum)
    tipos = ", ".join(sorted({t for _, g in outro_ano for t in g.tipos}))
    return Achado(
        situacao="inconclusivo",
        motivo="documento do tipo exigido só com outro ano-calendário: o período é da V11",
        explicacao=(
            f"Item {item.tipo_item}: há documento de {tipos}, mas de outro ano-calendário que "
            f"não {item.ano}. A V11 aponta o período."
        ),
        **comum,
    )


@registrar
class V04:
    codigo: ClassVar[str] = "V04"
    versao: ClassVar[str] = "v04-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {
                "dossie": dossie,
                "declaracao_anterior": _DECLARACAO_ANTERIOR,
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
