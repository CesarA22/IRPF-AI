"""Consultas do Verificador (#132). Só leitura; parâmetros, nunca interpolação."""

from typing import LiteralString

# `rodada`: o instante da última rodada gravada (`apontamentos.gravar`), lido antes dos fatos.
# `documentos_carregados`: false no dossiê cujos documentos de comprovação ainda não entraram
# (declaração entregue, ADR 0017); ausente vale true (combinado com o Sinapse).
DOSSIE: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN d.id AS id, d.ano_calendario AS ano_calendario,
       coalesce(toString(d.verificado_em), 'nenhuma') AS rodada,
       coalesce(d.documentos_carregados, true) AS documentos_carregados
"""

# Todas as verificações do Grafo 1, com status (as rejeitadas voltam para o motor encerrar os
# apontamentos delas), os CONFRONTA (o status de cada vínculo), a vigência própria (V14 e V15
# começam em 2026) e a base legal: só o FUNDAMENTA aprovado, de Dispositivo ou Interpretacao
# aprovado, não retirado (ADR 0005: o retirado fica com `ano_fim = 0`) e vigente no
# ano-calendário (a regra da ferramenta `base_da_verificacao` do #13, restrita ao aprovado).
# Sem ano conhecido, nada é afirmado como vigente: a base legal volta vazia. A base só
# proposta vem à parte (`base_legal_proposta`): o motor a lista sinalizada, nunca como base.
VERIFICACOES: LiteralString = """
MATCH (v:Verificacao:Normativo)
RETURN v.codigo AS codigo, v.nome AS nome, v.tipo AS tipo,
  coalesce(v.status, 'proposto') AS status, v.ano_inicio AS ano_inicio, v.ano_fim AS ano_fim,
  COLLECT {
    MATCH (v)<-[r:FUNDAMENTA]-(f:Normativo)
    WHERE $ano IS NOT NULL AND (f:Dispositivo OR f:Interpretacao)
      AND f.status = 'aprovado' AND r.status = 'aprovado'
      AND coalesce(f.situacao, '') <> 'retirado'
      AND coalesce(f.ano_inicio, $ano) <= $ano AND (f.ano_fim IS NULL OR f.ano_fim >= $ano)
    RETURN CASE WHEN f:Dispositivo THEN 'Dispositivo:' ELSE 'Interpretacao:' END + f.id AS ref
    ORDER BY ref
  } AS base_legal,
  COLLECT {
    // a base só proposta (nó ou vínculo): aparece sinalizada, nunca como base aprovada
    MATCH (v)<-[r:FUNDAMENTA]-(f:Normativo)
    WHERE $ano IS NOT NULL AND (f:Dispositivo OR f:Interpretacao)
      AND coalesce(f.status, 'proposto') <> 'rejeitado'
      AND coalesce(r.status, 'proposto') <> 'rejeitado'
      AND NOT (coalesce(f.status, 'proposto') = 'aprovado'
               AND coalesce(r.status, 'proposto') = 'aprovado')
      AND coalesce(f.situacao, '') <> 'retirado'
      AND coalesce(f.ano_inicio, $ano) <= $ano AND (f.ano_fim IS NULL OR f.ano_fim >= $ano)
    RETURN CASE WHEN f:Dispositivo THEN 'Dispositivo:' ELSE 'Interpretacao:' END + f.id AS ref
    ORDER BY ref
  } AS base_legal_proposta,
  COLLECT {
    // os CONFRONTA da verificação (elemento estrutural): o motor confere o status
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    RETURN {tipo: td.codigo, status: coalesce(c.status, 'proposto')} AS c ORDER BY c.tipo
  } AS confronta
ORDER BY codigo
"""
