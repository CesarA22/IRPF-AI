"""Taxonomia do Classificador: TipoDocumento, SUBSIDIA e pasta 5.x, só o que está aprovado.

Em produção vem do Grafo 1 (a ``pasta`` só existe lá: vem do seed privado, nunca do git).
Na avaliação offline vem do seed versionado, com o seed privado opcional para as pastas.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, LiteralString, Protocol

from irpf_ai.agents.classificador.modelos import Taxonomia, TipoNaTaxonomia

if TYPE_CHECKING:
    from irpf_ai.pipelines.seed import Seed

# Nó e relação aprovados; status ausente conta como proposto (ADR 0001, #13).
CONSULTA_TAXONOMIA = """
MATCH (td:TipoDocumento:Normativo)
WHERE td.status = 'aprovado' AND coalesce(td.classificavel, true)
OPTIONAL MATCH (td)-[r:SUBSIDIA]->(s:SecaoDeclaracao:Normativo)
WHERE r.status = 'aprovado' AND s.status = 'aprovado'
WITH td, s ORDER BY s.numero
RETURN td.codigo AS codigo, td.nome AS nome, td.pasta AS pasta,
       [n IN collect(s.numero) WHERE n IS NOT NULL] AS secoes
"""

CONSULTA_FORA_DO_ESCOPO = """
MATCH (s:SecaoDeclaracao:Normativo)
WHERE s.status = 'aprovado' AND s.em_escopo = false
RETURN s.numero AS numero
"""


class LeitorGrafo(Protocol):
    async def read(self, cypher: LiteralString) -> list[Any]: ...


def de_seed(seed: Seed, pastas: dict[str, str] | None = None) -> Taxonomia:
    pastas = pastas or {}
    tipos = {
        t.codigo: TipoNaTaxonomia(
            codigo=t.codigo,
            nome=t.nome,
            secoes=tuple(sorted(set(t.subsidia))),
            pasta=pastas.get(t.codigo),
        )
        for t in seed.tipos_documento
        if t.classificavel is not False
    }
    fora = frozenset(s.numero for s in seed.secoes if not s.em_escopo)
    return Taxonomia(tipos=tipos, fora_do_escopo=fora)


async def do_grafo(grafo: LeitorGrafo) -> Taxonomia:
    tipos: dict[str, TipoNaTaxonomia] = {}
    for r in await grafo.read(CONSULTA_TAXONOMIA):
        secoes = tuple(sorted({int(n) for n in r["secoes"]}))
        pasta = r["pasta"]
        tipos[str(r["codigo"])] = TipoNaTaxonomia(
            codigo=str(r["codigo"]),
            nome=str(r["nome"]),
            secoes=secoes,
            pasta=str(pasta) if pasta else None,
        )
    fora = frozenset(int(r["numero"]) for r in await grafo.read(CONSULTA_FORA_DO_ESCOPO))
    return Taxonomia(tipos=tipos, fora_do_escopo=fora)
