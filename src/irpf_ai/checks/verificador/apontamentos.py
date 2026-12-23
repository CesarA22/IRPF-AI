"""Apontamento no Grafo 2 (#132): `(:Dossie)-[:TEM_APONTAMENTO]->(:Apontamento)` e
`(:Apontamento)-[:FUNDAMENTADO_EM]->(:Documento)`.

- **Idempotente** por dossiê, verificação e alvo (`id` = sha256 dos três, `motor.id_apontamento`):
  rodar de novo atualiza o mesmo nó, sem duplicar.
- **Vigência**: numa rodada, o apontamento de uma verificação avaliada que não se repetiu (o
  documento chegou, o dado mudou) fica `vigente = false` com `encerrado_em`. Não se apaga: a
  decisão humana e a trilha ficam.
- **Decisão humana preservada**: `decisao` nasce `aberto` e só a API de confirmação a muda.
  Uma rodada nunca a sobrescreve.
- **Rastreabilidade**: `refs` (tudo o que a regra citou), `base_legal` (FUNDAMENTA aprovado),
  `FUNDAMENTADO_EM` só para documentos que INTEGRAM o mesmo dossiê, e as versões
  (`versao_carga` do motor, `versao_regra`). Os valores comparados vão em `valores_json`
  (propriedade do Neo4j não guarda lista de mapas).
"""

import json
from typing import Any, LiteralString

from neo4j import AsyncManagedTransaction, unit_of_work
from pydantic import BaseModel, ConfigDict

from irpf_ai.checks.verificador.motor import Relatorio, Resultado
from irpf_ai.graph.client import GraphClient

ENCERRAR: LiteralString = """
MATCH (:Dossie:Contribuinte {id: $dossie})-[:TEM_APONTAMENTO]->(a:Apontamento)
WHERE a.verificacao_codigo IN $avaliadas AND NOT a.id IN $ids AND a.vigente
SET a.vigente = false, a.encerrado_em = datetime()
RETURN count(a) AS encerrados
"""

GRAVAR: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
UNWIND $apontamentos AS ap
MERGE (a:Apontamento {id: ap.id})
  ON CREATE SET a:Contribuinte, a.criado_em = datetime(), a.decisao = 'aberto'
SET a.verificacao_codigo = ap.verificacao, a.dossie_id = $dossie, a.alvo = ap.alvo,
    a.situacao = ap.situacao, a.explicacao = ap.explicacao, a.refs = ap.refs,
    a.base_legal = ap.base_legal, a.valores_json = ap.valores_json,
    a.versao_carga = $versao_carga, a.versao_regra = ap.versao_regra,
    a.vigente = true, a.encerrado_em = null, a.atualizado_em = datetime()
MERGE (d)-[:TEM_APONTAMENTO]->(a)
WITH d, a, ap
OPTIONAL MATCH (a)-[velho:FUNDAMENTADO_EM]->()
DELETE velho
WITH DISTINCT d, a, ap
OPTIONAL MATCH (doc:Documento)-[:INTEGRA]->(d) WHERE doc.hash IN ap.documentos
FOREACH (x IN CASE WHEN doc IS NULL THEN [] ELSE [doc] END |
  MERGE (a)-[:FUNDAMENTADO_EM]->(x))
RETURN count(DISTINCT a) AS gravados
"""


class Gravacao(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    gravados: int
    encerrados: int


def _parametros(r: Resultado) -> dict[str, Any]:
    a = r.achado
    return {
        "id": r.id,
        "verificacao": a.verificacao,
        "alvo": a.alvo,
        "situacao": a.situacao,
        "explicacao": a.explicacao,
        "refs": [a.alvo, *a.refs, *a.documentos],
        "base_legal": list(r.base_legal),
        "valores_json": json.dumps(
            [v.model_dump(mode="json") for v in a.valores], ensure_ascii=False, sort_keys=True
        ),
        "versao_regra": r.versao_regra,
        "documentos": [d.removeprefix("Documento:") for d in a.documentos],
    }


async def gravar(
    cliente: GraphClient, relatorio: Relatorio, *, timeout_s: float = 10.0
) -> Gravacao:
    """Grava os apontamentos do relatório e encerra os que não se repetiram, numa transação."""
    apontamentos = [_parametros(r) for r in relatorio.apontamentos]

    @unit_of_work(timeout=timeout_s)
    async def transacao(tx: AsyncManagedTransaction) -> Gravacao:
        encerrar = await tx.run(
            ENCERRAR,
            dossie=relatorio.dossie,
            avaliadas=list(relatorio.avaliadas),
            ids=[a["id"] for a in apontamentos],
        )
        encerrados = (await encerrar.single(strict=True))["encerrados"]
        gravados = 0
        if apontamentos:
            gravar_ = await tx.run(
                GRAVAR,
                dossie=relatorio.dossie,
                apontamentos=apontamentos,
                versao_carga=relatorio.versao_motor,
            )
            registro = await gravar_.single()
            gravados = registro["gravados"] if registro is not None else 0
        return Gravacao(gravados=gravados, encerrados=encerrados)

    async with cliente.write_session() as sessao:
        return await sessao.execute_write(transacao)
