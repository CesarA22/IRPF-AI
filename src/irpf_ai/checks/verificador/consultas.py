"""Consultas do Verificador (#132). Só leitura; parâmetros, nunca interpolação."""

from typing import LiteralString

DOSSIE: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN d.id AS id, d.ano_calendario AS ano_calendario
"""

# As verificações do Grafo 1 (rejeitadas ficam de fora) e a base legal de cada uma: só o
# FUNDAMENTA aprovado, de Dispositivo ou Interpretacao aprovado e vigente no ano-calendário
# (a mesma regra da ferramenta `base_da_verificacao` do #13, restrita ao que é aprovado).
VERIFICACOES: LiteralString = """
MATCH (v:Verificacao:Normativo)
WHERE coalesce(v.status, 'proposto') <> 'rejeitado'
RETURN v.codigo AS codigo, v.nome AS nome, v.tipo AS tipo,
  coalesce(v.status, 'proposto') AS status,
  COLLECT {
    MATCH (v)<-[r:FUNDAMENTA]-(f:Normativo)
    WHERE (f:Dispositivo OR f:Interpretacao)
      AND f.status = 'aprovado' AND r.status = 'aprovado'
      AND coalesce(f.ano_inicio, $ano) <= $ano AND (f.ano_fim IS NULL OR f.ano_fim >= $ano)
    RETURN CASE WHEN f:Dispositivo THEN 'Dispositivo:' ELSE 'Interpretacao:' END + f.id AS ref
    ORDER BY ref
  } AS base_legal
ORDER BY codigo
"""
