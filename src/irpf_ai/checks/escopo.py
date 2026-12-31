"""Escopo do Grafo 2 por DOSSIÊ e ano-calendário (decisão do Maestro sobre o ADR 0003).

O item é da pessoa (`POSSUI`), e a mesma pessoa pode ter mais de um dossiê (outro ano, ou uma
carga de referência). Então "os itens do dossiê" não são "os itens das pessoas do dossiê":

- **Item do dossiê `d`**: da pessoa titular ou dependente de `d`, E com Saldo ou Movimento no
  ano-calendário de `d`, OU referido por um Documento que INTEGRA `d`.
- **Dossiê em análise** (`status` `aberto` ou `em_analise`; os outros valores do ADR 0003 são
  `concluido` e `arquivado`): só esses entram em contagens e rankings entre dossiês. Uma
  pergunta sobre um dossiê específico continua valendo para qualquer status.
- **Movimento do dossiê**: só o do ano-calendário (`date(m.data).year = d.ano_calendario`).
  Movimento sem data não conta: não há como situá-lo no ano.

Os fragmentos são Cypher e supõem as variáveis `d` (Dossie), `i` (ItemPatrimonial) e, no
movimento, `m` (Movimento).
"""

# Status de fluxo de trabalho do Dossie que contam como "em análise" (decisão do Maestro,
# ADR 0003 seção 4). Sintéticos: `aberto`.
STATUS_EM_ANALISE: tuple[str, ...] = ("aberto", "em_analise")

# TODO(#87): TRANSIÇÃO. Dossie sem `status` conta como `em_analise` só até toda carga gravar o
# campo; depois disso, sem status passa a NÃO contar (tirar o coalesce e este valor).
STATUS_NA_TRANSICAO = "em_analise"

DOSSIE_EM_ANALISE = (
    f"coalesce(d.status, '{STATUS_NA_TRANSICAO}') IN ["
    + ", ".join(f"'{s}'" for s in STATUS_EM_ANALISE)
    + "]"
)

# Dossiê sintético (#11, ADR 0003): a marca de toda carga sintética, ou o prefixo do id, que nunca
# colide com dossiê real. Os agregados do chat deixam esses de fora, salvo pedido explícito.
DOSSIE_SINTETICO = "(coalesce(d.sintetico, false) OR d.id STARTS WITH 'SINT-')"

ITEM_DO_DOSSIE = """(
  EXISTS { MATCH (i)-[:TEM_SALDO]->(s_esc:Saldo)
           WHERE date(s_esc.data).year = d.ano_calendario }
  OR EXISTS { MATCH (i)-[:TEM_MOVIMENTO]->(m_esc:Movimento)
              WHERE date(m_esc.data).year = d.ano_calendario }
  OR EXISTS { MATCH (i)<-[:REFERE_SE_A]-(:Documento)-[:INTEGRA]->(d) }
)"""

# Movimento `m` do ano-calendário do dossiê `d` (sem data, não conta).
MOVIMENTO_NO_ANO = "(m.data IS NOT NULL AND date(m.data).year = d.ano_calendario)"
