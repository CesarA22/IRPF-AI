"""V02: bens e aplicações sem documento de atualização (#132).

"Todo bem ou aplicação da declaração anterior precisa de documento que atualize sua situação
em 31/12." A regra lê do Grafo 1, sem tipo fixo no código (partição combinada com o Sinapse):

- **Itens da V02:** os do dossiê (``ITEM_DO_DOSSIE``) cujo ``TipoItem`` NÃO é da V04
  (``particao.TIPOS_DA_V04``, lido do grafo). Hoje: conta e aplicação, imóvel, empréstimo
  concedido, aplicação e entidade controlada no exterior, dívida e financiamento.
- **Exigências avaliadas:** TODAS as incondicionais do ``EXIGE`` desses tipos, sem filtrar pelo
  ``CONFRONTA`` da V02. As condicionais ficam com a verificação que sabe avaliar a condição.
- **Grupo atendido:** algum documento de um tipo do grupo, ``REFERE_SE_A`` o item, ``INTEGRA``
  o dossiê e é do ano-calendário dele.

O que se aponta é o de ``regras.exigencias``, comum com a V04: um achado por item, pendente
quando falta um grupo; inconclusivo quando o grupo só tem documento de outro ano (a V11 aponta
o período) ou sem ano, ou o dossiê não tem ano.
"""

from __future__ import annotations

from typing import ClassVar, LiteralString

from irpf_ai.checks.escopo import ITEM_DO_DOSSIE
from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, registrar
from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR, TIPOS_DA_V04
from irpf_ai.checks.verificador.regras import exigencias

CONSULTA: LiteralString = (
    """
MATCH (d:Dossie:Contribuinte {id: $dossie})
WITH d, """
    + TIPOS_DA_V04
    + """ AS tipos_da_v04
MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
WHERE NOT i.tipo_codigo IN tipos_da_v04 AND """
    + ITEM_DO_DOSSIE
    + """
MATCH (ti:TipoItem:Normativo {codigo: i.tipo_codigo})-[e:EXIGE]->(td:TipoDocumento:Normativo)
WHERE e.condicao IS NULL
  AND coalesce(e.status, 'proposto') <> 'rejeitado'
  AND coalesce(ti.status, 'proposto') <> 'rejeitado'
  AND coalesce(td.status, 'proposto') <> 'rejeitado'
RETURN DISTINCT i.id AS item, d.ano_calendario AS ano,
  ti.codigo AS tipo_item, coalesce(ti.status, 'proposto') AS status_ti,
  e.grupo AS grupo, e.condicao AS condicao, coalesce(e.status, 'proposto') AS status_e,
  td.codigo AS tipo_documento, coalesce(td.status, 'proposto') AS status_td,
  COLLECT {
    MATCH (i)<-[:REFERE_SE_A]-(doc:Documento)-[:INTEGRA]->(d)
    WHERE doc.tipo_codigo = td.codigo
    RETURN {hash: doc.hash, ano: doc.ano_calendario} AS documento
  } AS documentos
ORDER BY item, grupo, tipo_documento
"""
)


@registrar
class V02:
    codigo: ClassVar[str] = "V02"
    versao: ClassVar[str] = "v02-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {"dossie": dossie, "declaracao_anterior": DECLARACAO_ANTERIOR},
            timeout_s=10.0,
        )
        return exigencias.achados(self.codigo, linhas)


__all__ = ["CONSULTA", "V02"]
