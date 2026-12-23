"""Partição das exigências de documento entre a V02 e a V04 (#132, combinada com o Forja).

Pelo ``TipoItem`` do alvo, lida do Grafo 1 (sem tipo fixo no código): os tipos da V04
(participação societária e ações em custódia, hoje) são os que EXIGEM, sem condição, algum
``TipoDocumento`` que a V04 CONFRONTA, fora a própria declaração anterior. A V04 avalia todas
as exigências incondicionais desses tipos; a V02, as dos demais. As exigências condicionais
ficam com a verificação que sabe avaliar a condição (alteração societária na V04, ata de
lucros na V14).

``TIPOS_DA_V04`` é uma subconsulta Cypher (COLLECT) que devolve a lista de códigos; ela não
depende de variável externa e recebe só o parâmetro ``$declaracao_anterior``.
"""

from typing import LiteralString

DECLARACAO_ANTERIOR = "TD-DECLARACAO-ANTERIOR"

TIPOS_DA_V04: LiteralString = """COLLECT {
  MATCH (:Verificacao:Normativo {codigo: 'V04'})-[c4:CONFRONTA]->(td4:TipoDocumento:Normativo)
  WHERE coalesce(c4.status, 'proposto') <> 'rejeitado' AND td4.codigo <> $declaracao_anterior
  MATCH (t4:TipoItem:Normativo)-[x4:EXIGE]->(td4)
  WHERE x4.condicao IS NULL AND coalesce(x4.status, 'proposto') <> 'rejeitado'
  RETURN DISTINCT t4.codigo AS codigo
}"""
