"""V04: participações e ativos em custódia sem suporte (#132).

"Toda participação societária e todo ativo em custódia da declaração anterior precisa de
balanço ou posição de custódia em 31/12." A regra lê do Grafo 1, sem tipo fixo no código:

- **Itens da V04:** os do dossiê (``ITEM_DO_DOSSIE``) dos ``TipoItem`` da V04
  (``particao.TIPOS_DA_V04``): os que EXIGEM, sem condição, algum ``TipoDocumento`` que a V04
  CONFRONTA, fora a declaração anterior. Hoje, participação societária e ações em custódia.
  A V02 fica com os demais tipos (partição combinada com o Forja).
- **Exigências avaliadas:** todas as incondicionais desses tipos (o informe financeiro das
  ações inclusive) e as condicionais cuja condição a V04 sabe avaliar (``CONDICOES``): a
  alteração societária no ano (aumento de capital, cessão de quotas), que exige o ato
  societário. A ata de lucros é da V14.
- **Condição:** avaliada em código pelos ``Movimento`` do item no ano-calendário do dossiê.
- **Grupo atendido:** algum documento de um tipo do grupo, ``REFERE_SE_A`` o item, ``INTEGRA``
  o dossiê e é do ano-calendário dele.

O que se aponta é o de ``regras.exigencias``, comum com a V02: um achado por item,
``pendente`` quando falta um grupo; ``inconclusivo`` quando o grupo só tem documento de outro
ano (é a V11 que aponta o período) ou sem ano, ou o dossiê não tem ano. Elementos do Grafo 1
só propostos entram, com o status em ``status_grafo1``: o motor os sinaliza. Rejeitados ficam
fora.
"""

from __future__ import annotations

from typing import ClassVar, LiteralString

from irpf_ai.checks.escopo import ITEM_DO_DOSSIE
from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, registrar
from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR, TIPOS_DA_V04
from irpf_ai.checks.verificador.regras import exigencias

# Condição da exigência (texto do seed, ``EXIGE.condicao``) → tipos de Movimento que a fazem
# ocorrer no ano. Só as que a V04 avalia; as outras são de outras verificações.
CONDICOES: dict[str, frozenset[str]] = {
    "houve alteração societária no ano": frozenset({"aumento_capital", "cessao_quotas"}),
}

CONSULTA: LiteralString = (
    """
MATCH (d:Dossie:Contribuinte {id: $dossie})
WITH d, """
    + TIPOS_DA_V04
    + """ AS tipos
MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
WHERE i.tipo_codigo IN tipos AND """
    + ITEM_DO_DOSSIE
    + """
MATCH (ti:TipoItem:Normativo {codigo: i.tipo_codigo})-[e:EXIGE]->(td:TipoDocumento:Normativo)
WHERE coalesce(e.status, 'proposto') <> 'rejeitado'
  AND coalesce(ti.status, 'proposto') <> 'rejeitado'
  AND coalesce(td.status, 'proposto') <> 'rejeitado'
  AND (e.condicao IS NULL OR e.condicao IN $condicoes)
RETURN DISTINCT i.id AS item, d.ano_calendario AS ano,
  ti.codigo AS tipo_item, coalesce(ti.status, 'proposto') AS status_ti,
  COLLECT {
    // os vínculos que põem o tipo do item na V04 (a âncora da partição)
    MATCH (va:Verificacao:Normativo {codigo: 'V04'})-[ca:CONFRONTA]->(tda:TipoDocumento:Normativo)
          <-[xa:EXIGE]-(ti)
    WHERE xa.condicao IS NULL AND tda.codigo <> $declaracao_anterior
      AND coalesce(va.status, 'proposto') <> 'rejeitado'
      AND coalesce(ca.status, 'proposto') <> 'rejeitado'
      AND coalesce(tda.status, 'proposto') <> 'rejeitado'
      AND coalesce(xa.status, 'proposto') <> 'rejeitado'
    UNWIND [coalesce(ca.status, 'proposto'), coalesce(tda.status, 'proposto'),
            coalesce(xa.status, 'proposto')] AS st
    RETURN DISTINCT st
  } AS status_ancora,
  COLLECT {
    // a mesma âncora com a IDENTIDADE de cada elemento, para os motivos do motor (#185)
    MATCH (va:Verificacao:Normativo {codigo: 'V04'})-[ca:CONFRONTA]->(tda:TipoDocumento:Normativo)
          <-[xa:EXIGE]-(ti)
    WHERE xa.condicao IS NULL AND tda.codigo <> $declaracao_anterior
      AND coalesce(va.status, 'proposto') <> 'rejeitado'
      AND coalesce(ca.status, 'proposto') <> 'rejeitado'
      AND coalesce(tda.status, 'proposto') <> 'rejeitado'
      AND coalesce(xa.status, 'proposto') <> 'rejeitado'
    RETURN DISTINCT {tipo_documento: tda.codigo, exige: coalesce(xa.status, 'proposto')} AS a
    ORDER BY a.tipo_documento
  } AS ancora,
  e.grupo AS grupo, e.condicao AS condicao, coalesce(e.status, 'proposto') AS status_e,
  td.codigo AS tipo_documento, coalesce(td.status, 'proposto') AS status_td,
  COLLECT {
    MATCH (i)<-[:REFERE_SE_A]-(doc:Documento)-[:INTEGRA]->(d)
    WHERE doc.tipo_codigo = td.codigo
    RETURN {hash: doc.hash, ano: doc.ano_calendario} AS documento
  } AS documentos,
  COLLECT {
    MATCH (i)-[:TEM_MOVIMENTO]->(m:Movimento)
    WHERE m.data IS NOT NULL AND d.ano_calendario IS NOT NULL
      AND date(m.data).year = d.ano_calendario
    RETURN {id: m.id, tipo: m.tipo} AS movimento ORDER BY movimento.id
  } AS movimentos
ORDER BY item, grupo, tipo_documento
"""
)


@registrar
class V04:
    codigo: ClassVar[str] = "V04"
    versao: ClassVar[str] = "v04-0.3"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {
                "dossie": dossie,
                "declaracao_anterior": DECLARACAO_ANTERIOR,
                "condicoes": sorted(CONDICOES),
            },
            timeout_s=10.0,
        )
        return exigencias.achados(self.codigo, linhas, CONDICOES)


__all__ = ["CONDICOES", "CONSULTA", "V04"]
