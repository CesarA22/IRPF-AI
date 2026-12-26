"""Membros do dossiê de um documento: o titular e os dependentes (#91, #115).

Função única, combinada com o Sinapse (ADR 0009): o Extrator a usa para recusar documento de
pessoa fora do dossiê, e o papel do titular (#115) a usa para o mesmo conceito. Só
pseudônimos (``id_pseudonimo``), nunca CPF ou nome.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import LiteralString

from irpf_ai.graph.client import GraphClient

MEMBROS_DO_DOSSIE: LiteralString = """
MATCH (:Documento {hash: $hash})-[:INTEGRA]->(d:Dossie)
OPTIONAL MATCH (p:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(d)
RETURN d.id AS dossie, d.ano_calendario AS ano_calendario,
       coalesce(d.sintetico, false) AS sintetico,
       [x IN collect(DISTINCT p.id_pseudonimo) WHERE x IS NOT NULL] AS membros
"""


class DossieAmbiguoError(ValueError):
    """O documento está ligado a mais de um dossiê (a ingestão e as cargas não deixam)."""


@dataclass(frozen=True)
class Membros:
    dossie: str
    ano_calendario: int | None
    sintetico: bool
    pseudonimos: frozenset[str]


async def membros_do_dossie(graph: GraphClient, hash_sha256: str) -> Membros | None:
    """Titular e dependentes do dossiê que o documento ``INTEGRA``; ``None`` sem dossiê."""
    registros = await graph.read(MEMBROS_DO_DOSSIE, {"hash": hash_sha256})
    if len(registros) > 1:
        raise DossieAmbiguoError
    if not registros:
        return None
    r = registros[0]
    ano = r["ano_calendario"]
    return Membros(
        dossie=str(r["dossie"]),
        ano_calendario=int(ano) if ano is not None else None,
        sintetico=bool(r["sintetico"]),
        pseudonimos=frozenset(str(x) for x in r["membros"]),
    )
