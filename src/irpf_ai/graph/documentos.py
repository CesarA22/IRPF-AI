"""Nó do documento recebido no Grafo 2 (#5): `(:Documento:Contribuinte)-[:INTEGRA]->(:Dossie)`.

Contrato do ADR 0003: `Documento` é chaveado por `hash`; `tipo_codigo` fica para o
Classificador. Dossiê criado aqui nasce `em_analise` (ADR 0003, seção 4; transição no #87). Tudo é MERGE: o reenvio do mesmo documento refaz a escrita sem duplicar, e é
assim que uma falha do Neo4j depois da gravação no Postgres se resolve.
"""

from typing import LiteralString

from irpf_ai.graph.client import GraphClient

INTEGRAR: LiteralString = """
MERGE (d:Dossie {id: $dossie_id})
  ON CREATE SET d:Contribuinte, d.status = 'em_analise', d.recebido_via = 'ingestao',
                d.criado_em = datetime()
MERGE (doc:Documento {hash: $hash})
  ON CREATE SET doc:Contribuinte, doc.id = $id, doc.mime = $mime, doc.paginas = $paginas,
                doc.status = 'recebido', doc.recebido_via = 'ingestao',
                doc.recebido_em = datetime()
SET doc.ano_calendario = coalesce(doc.ano_calendario, $ano_calendario)
MERGE (doc)-[:INTEGRA]->(d)
RETURN doc.id AS id
"""


async def integrar_documento(
    graph: GraphClient,
    *,
    id: str,
    hash_sha256: str,
    dossie_id: str,
    mime: str,
    paginas: int,
    ano_calendario: int | None,
    timeout_s: float | None = None,
) -> None:
    await graph.write(
        INTEGRAR,
        {
            "id": id,
            "hash": hash_sha256,
            "dossie_id": dossie_id,
            "mime": mime,
            "paginas": paginas,
            "ano_calendario": ano_calendario,
        },
        timeout_s=timeout_s,
    )
