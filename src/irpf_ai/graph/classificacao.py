"""Classificação do ``:Documento`` no Grafo 2 (#92, ADR 0008 seção 6).

O Classificador grava a proposta; o consultor confirma ou corrige; a métrica de aceite lê as
decisões. Regras do contrato:
- só o documento da ingestão (``recebido_via = 'ingestao'``) é tocado: a declaração anterior
  (#80) nasce tipada pela carga do Garimpo;
- sempre ``SET +=`` ou ``SET`` de propriedade, nunca a troca do mapa inteiro: o nó tem
  propriedades do Forja, do Garimpo e do Sinapse;
- a proposta só reescreve proposta ou abstenção. A decisão do consultor (``confirmado`` ou
  ``corrigido``) fica: reprocessar o documento não a desfaz;
- nada do texto do documento vai para o nó: só códigos do Grafo 1, números de seção, a pasta
  do ``TipoDocumento``, frases fixas e refs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, LiteralString

from irpf_ai.graph.client import GraphClient

PROPOR: LiteralString = """
MATCH (doc:Documento {hash: $hash})
WHERE doc.recebido_via = 'ingestao'
  AND (doc.classificacao_status IS NULL
       OR doc.classificacao_status IN ['proposto', 'abstencao'])
SET doc += $props, doc.classificado_em = datetime()
RETURN doc.id AS id
"""

LER: LiteralString = """
MATCH (doc:Documento {id: $id})
WHERE doc.recebido_via = 'ingestao'
RETURN doc.classificacao_status AS status, doc.tipo_codigo AS tipo_codigo,
       coalesce(doc.secoes, []) AS secoes, doc.pasta AS pasta,
       doc.classificacao_camada AS camada, doc.classificacao_confianca AS confianca,
       doc.classificacao_versao AS versao,
       coalesce(doc.classificacao_justificativa, []) AS justificativa,
       coalesce(doc.classificacao_fontes, []) AS fontes,
       coalesce(doc.classificacao_candidatos, []) AS candidatos,
       doc.classificacao_motivo AS motivo,
       doc.tipo_proposto AS tipo_proposto,
       coalesce(doc.secoes_propostas, []) AS secoes_propostas,
       doc.confirmado_por AS confirmado_por, toString(doc.confirmado_em) AS confirmado_em,
       toString(doc.classificado_em) AS classificado_em
"""

# Confirma só a proposta que o consultor viu: mesmo tipo e mesmas seções. Se o Classificador
# reescreveu a proposta no meio do caminho, nada muda e a resposta diz o estado atual.
CONFIRMAR: LiteralString = """
MATCH (doc:Documento {id: $id})
WHERE doc.recebido_via = 'ingestao'
WITH doc, coalesce(doc.classificacao_status = 'proposto' AND doc.tipo_codigo = $tipo_codigo
                   AND doc.secoes = $secoes, false) AS confere
FOREACH (_ IN CASE WHEN confere THEN [1] ELSE [] END |
  SET doc.classificacao_status = 'confirmado', doc.confirmado_por = $usuario,
      doc.confirmado_em = datetime())
RETURN confere, doc.classificacao_status AS status
"""

# A primeira decisão guarda o que foi proposto (tipo_proposto, secoes_propostas), para a
# métrica; uma correção seguida não apaga a proposta original. Na abstenção corrigida, os dois
# ficam nulos (ausentes). A camada e a confiança da proposta ficam como estavam. Documento
# ainda sem classificação não é corrigido: não volta linha.
CORRIGIR: LiteralString = """
MATCH (doc:Documento {id: $id})
WHERE doc.recebido_via = 'ingestao' AND doc.classificacao_status IS NOT NULL
WITH doc, doc.classificacao_status = 'corrigido' AS ja_corrigido
SET doc.tipo_proposto = CASE WHEN ja_corrigido THEN doc.tipo_proposto ELSE doc.tipo_codigo END,
    doc.secoes_propostas = CASE WHEN ja_corrigido THEN doc.secoes_propostas ELSE doc.secoes END
SET doc += $props, doc.classificacao_status = 'corrigido', doc.confirmado_por = $usuario,
    doc.confirmado_em = datetime()
RETURN doc.classificacao_status AS status
"""

DECISOES: LiteralString = """
MATCH (doc:Documento)
WHERE doc.recebido_via = 'ingestao' AND doc.classificacao_status IS NOT NULL
RETURN doc.classificacao_status AS status, doc.classificacao_camada AS camada,
       doc.tipo_codigo AS tipo_codigo, doc.secoes AS secoes,
       doc.tipo_proposto AS tipo_proposto, doc.secoes_propostas AS secoes_propostas
"""


async def propor(graph: GraphClient, hash_sha256: str, props: Mapping[str, Any]) -> bool:
    """Grava a proposta (ou a abstenção). False: o documento não é da ingestão, não existe ou
    já foi decidido pelo consultor (nada muda)."""
    registros = await graph.write(PROPOR, {"hash": hash_sha256, "props": dict(props)})
    return bool(registros)


async def ler(graph: GraphClient, documento_id: str) -> dict[str, Any] | None:
    registros = await graph.read(LER, {"id": documento_id})
    return dict(registros[0]) if registros else None


async def confirmar(
    graph: GraphClient, documento_id: str, tipo_codigo: str, secoes: Sequence[int], usuario: str
) -> tuple[bool, str | None] | None:
    """(confirmou, status atual), ou None se o documento da ingestão não existe."""
    registros = await graph.write(
        CONFIRMAR,
        {
            "id": documento_id,
            "tipo_codigo": tipo_codigo,
            "secoes": list(secoes),
            "usuario": usuario,
        },
    )
    if not registros:
        return None
    return bool(registros[0]["confere"]), registros[0]["status"]


async def corrigir(
    graph: GraphClient,
    documento_id: str,
    *,
    tipo_codigo: str,
    secoes: Sequence[int],
    pasta: str | None,
    usuario: str,
) -> bool:
    """False se o documento da ingestão não existe ou ainda não foi classificado."""
    props = {"tipo_codigo": tipo_codigo, "secoes": list(secoes), "pasta": pasta}
    registros = await graph.write(
        CORRIGIR, {"id": documento_id, "props": props, "usuario": usuario}
    )
    return bool(registros)


async def decisoes(graph: GraphClient) -> list[dict[str, Any]]:
    return [dict(r) for r in await graph.read(DECISOES)]
