"""Escopo do Grafo 2 por DOSSIÊ e ano-calendário (decisão do Maestro sobre o ADR 0003).

O item é da pessoa (`POSSUI`), e a mesma pessoa pode ter mais de um dossiê (outro ano, ou uma
carga de referência). Então "os itens do dossiê" não são "os itens das pessoas do dossiê":

- **Item do dossiê `d`**: da pessoa titular ou dependente de `d`, E com Saldo ou Movimento no
  ano-calendário de `d`, OU referido por um Documento que INTEGRA `d`.
- **Dossiê em análise**: só esses entram em contagens e rankings entre dossiês. Uma pergunta
  sobre um dossiê específico continua valendo para qualquer status.

Os fragmentos são Cypher e supõem as variáveis `d` (Dossie) e `i` (ItemPatrimonial).
"""

# Status de fluxo de trabalho do Dossie que contam como "em análise" (sintéticos: `aberto`).
# Sem status, conta (o contrato exige o campo; na falta, melhor aparecer do que sumir).
STATUS_EM_ANALISE: tuple[str, ...] = ("aberto", "em_andamento", "em_analise")

DOSSIE_EM_ANALISE = (
    "coalesce(d.status, 'aberto') IN [" + ", ".join(f"'{s}'" for s in STATUS_EM_ANALISE) + "]"
)

ITEM_DO_DOSSIE = """(
  EXISTS { MATCH (i)-[:TEM_SALDO]->(s_esc:Saldo)
           WHERE date(s_esc.data).year = d.ano_calendario }
  OR EXISTS { MATCH (i)-[:TEM_MOVIMENTO]->(m_esc:Movimento)
              WHERE date(m_esc.data).year = d.ano_calendario }
  OR EXISTS { MATCH (i)<-[:REFERE_SE_A]-(:Documento)-[:INTEGRA]->(d) }
)"""
