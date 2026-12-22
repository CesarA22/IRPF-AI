"""Nó do documento recebido no Grafo 2 (#5): `(:Documento:Contribuinte)-[:INTEGRA]->(:Dossie)`.

Contrato do ADR 0003: `Documento` é chaveado por `hash`; `tipo_codigo` fica para o
Classificador. Dossiê criado aqui nasce `em_analise` (ADR 0003, seção 4; transição no #87).
Tudo é MERGE: o reenvio do mesmo documento refaz a escrita sem duplicar, e é assim que uma
falha do Neo4j depois da gravação no Postgres se resolve. Documento de outro dossiê não é
ligado (409 no router).
"""

from typing import LiteralString

from irpf_ai.graph.client import GraphClient

# Dossiês a que o documento (pelo hash) já está ligado, venha de onde vier (a carga do #80
# também cria Documento com INTEGRA, sem linha no Postgres).
DOSSIES_DO_DOCUMENTO: LiteralString = """
MATCH (:Documento {hash: $hash})-[:INTEGRA]->(d:Dossie)
RETURN collect(DISTINCT d.id) AS dossies
"""

# A guarda vem antes do MERGE, na mesma consulta: com o documento ligado a outro dossiê,
# nada é escrito e não volta linha. No mesmo dossiê, o que já existe (dados do #80) fica, e os
# atributos da ingestão só preenchem o que falta.
INTEGRAR: LiteralString = """
OPTIONAL MATCH (:Documento {hash: $hash})-[:INTEGRA]->(outro:Dossie)
  WHERE outro.id <> $dossie_id
WITH count(outro) AS conflitos
WHERE conflitos = 0
MERGE (d:Dossie {id: $dossie_id})
  ON CREATE SET d:Contribuinte, d.status = 'em_analise', d.recebido_via = 'ingestao',
                d.criado_em = datetime()
MERGE (doc:Documento {hash: $hash})
  ON CREATE SET doc:Contribuinte
SET doc.id = coalesce(doc.id, $id),
    doc.mime = coalesce(doc.mime, $mime),
    doc.paginas = coalesce(doc.paginas, $paginas),
    doc.status = coalesce(doc.status, 'recebido'),
    doc.recebido_via = coalesce(doc.recebido_via, 'ingestao'),
    doc.recebido_em = coalesce(doc.recebido_em, datetime()),
    doc.ano_calendario = coalesce(doc.ano_calendario, $ano_calendario)
MERGE (doc)-[:INTEGRA]->(d)
RETURN doc.id AS id
"""


async def dossies_do_documento(
    graph: GraphClient, hash_sha256: str, *, timeout_s: float | None = None
) -> list[str]:
    registros = await graph.read(DOSSIES_DO_DOCUMENTO, {"hash": hash_sha256}, timeout_s=timeout_s)
    return [str(d) for d in registros[0]["dossies"]] if registros else []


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
) -> bool:
    """True se o documento ficou ligado ao dossiê; False se já é de outro (nada escrito)."""
    registros = await graph.write(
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
    return bool(registros)
