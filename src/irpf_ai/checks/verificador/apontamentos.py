"""Apontamento no Grafo 2 (#132): `(:Dossie)-[:TEM_APONTAMENTO]->(:Apontamento)` e
`(:Apontamento)-[:FUNDAMENTADO_EM]->(:Documento)`.

- **Idempotente** por dossiê, verificação e alvo (`id` = sha256 dos três, `motor.id_apontamento`):
  rodar de novo atualiza o mesmo nó, sem duplicar.
- **Rodada ultrapassada não grava**: se outra rodada do dossiê gravou depois que esta começou a
  ler, o relatório é velho. Ele encerraria o que a outra apontou e reabriria o que ela
  encerrou, então a gravação é recusada (`RodadaUltrapassadaError`) sem mudar nada. A marca é
  `Dossie.verificado_em`, conferida e trocada com o nó travado, na mesma transação.
- **Evidência do próprio dossiê**: toda ref `Documento:<hash>` de um apontamento (em
  `documentos`, em `refs` ou num lado de valor comparado: `Achado.citacoes`) precisa INTEGRAR
  o dossiê. Se alguma for de outro dossiê ou não
  existir, a gravação inteira é recusada (`EvidenciaForaDoDossieError`) antes de mudar
  qualquer coisa: a rodada anterior fica como estava.
- **Vigência**: numa rodada, o apontamento de uma verificação avaliada que não se repetiu (o
  documento chegou, o dado mudou) fica `vigente = false` com `encerrado_em` e
  `motivo_encerramento = nao_reproduzido`. O de uma verificação rejeitada no Grafo 1 é
  encerrado com `verificacao_rejeitada`. O de verificação só não implementada ou fora de
  vigência fica como está. Nada se apaga: a decisão humana e a trilha ficam.
- **Decisão humana preservada**: `decisao` nasce `aberto` e só a API de confirmação a muda.
  Uma rodada nunca a sobrescreve.
- **Rastreabilidade**: `refs` (tudo o que a regra citou, `Achado.citacoes`), `base_legal`
  (FUNDAMENTA aprovado), `FUNDAMENTADO_EM` para os documentos confrontados (`documentos` e os
  dos valores) e as versões (`versao_carga` do motor, `versao_regra`). Os valores comparados
  vão em `valores_json` (propriedade do Neo4j não guarda lista de mapas).
"""

import json
from typing import Any, LiteralString

from neo4j import AsyncManagedTransaction, unit_of_work
from pydantic import BaseModel, ConfigDict

from irpf_ai.checks.verificador.motor import Relatorio, Resultado
from irpf_ai.graph.client import GraphClient

# A escrita em `trava_verificacao` trava o nó ANTES da leitura de `verificado_em`: a segunda
# gravação concorrente espera a primeira e lê a marca que ela deixou.
ABRIR_RODADA: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
SET d.trava_verificacao = true
WITH d, coalesce(toString(d.verificado_em), 'nenhuma') AS anterior
SET d.verificado_em = datetime.realtime()
REMOVE d.trava_verificacao
RETURN anterior
"""

DOCUMENTOS_FORA: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
OPTIONAL MATCH (doc:Documento)-[:INTEGRA]->(d) WHERE doc.hash IN $hashes
WITH collect(doc.hash) AS do_dossie
RETURN [h IN $hashes WHERE NOT h IN do_dossie] AS fora
"""

ENCERRAR: LiteralString = """
MATCH (:Dossie:Contribuinte {id: $dossie})-[:TEM_APONTAMENTO]->(a:Apontamento)
WHERE a.vigente AND (
  (a.verificacao_codigo IN $avaliadas AND NOT a.id IN $ids)
  OR a.verificacao_codigo IN $rejeitadas
)
SET a.vigente = false, a.encerrado_em = datetime(),
    a.motivo_encerramento = CASE WHEN a.verificacao_codigo IN $rejeitadas
      THEN 'verificacao_rejeitada' ELSE 'nao_reproduzido' END
RETURN count(a) AS encerrados
"""

GRAVAR: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
UNWIND $apontamentos AS ap
MERGE (a:Apontamento {id: ap.id})
  ON CREATE SET a:Contribuinte, a.criado_em = datetime(), a.decisao = 'aberto'
SET a.verificacao_codigo = ap.verificacao, a.dossie_id = $dossie, a.alvo = ap.alvo,
    a.situacao = ap.situacao, a.explicacao = ap.explicacao, a.refs = ap.refs,
    a.base_legal = ap.base_legal, a.base_legal_pendente = ap.base_legal_pendente,
    a.base_legal_proposta = ap.base_legal_proposta, a.valores_json = ap.valores_json,
    a.versao_carga = $versao_carga, a.versao_regra = ap.versao_regra,
    a.vigente = true, a.encerrado_em = null, a.motivo_encerramento = null,
    a.atualizado_em = datetime()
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

_DOCUMENTO = "Documento:"


class EvidenciaForaDoDossieError(ValueError):
    """Um apontamento cita documento que não INTEGRA o dossiê (de outro, ou inexistente)."""

    def __init__(self, dossie: str, hashes: list[str]) -> None:
        self.hashes = hashes
        super().__init__(f"{len(hashes)} documento(s) citado(s) fora do dossiê {dossie}")


class RodadaUltrapassadaError(RuntimeError):
    """Outra rodada do dossiê gravou depois que esta começou a ler: rode de novo."""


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
        "refs": list(a.citacoes),
        "base_legal": list(r.base_legal),
        "base_legal_pendente": r.base_legal_pendente,
        "base_legal_proposta": list(r.base_legal_proposta),
        "valores_json": json.dumps(
            [v.model_dump(mode="json") for v in a.valores], ensure_ascii=False, sort_keys=True
        ),
        "versao_regra": r.versao_regra,
        "documentos": [d.removeprefix(_DOCUMENTO) for d in a.documentos_confrontados],
    }


async def gravar(
    cliente: GraphClient, relatorio: Relatorio, *, timeout_s: float = 10.0
) -> Gravacao:
    """Confere a rodada e a evidência, grava os apontamentos e encerra os que não valem mais,
    numa transação. Ultrapassada por outra rodada, ou com evidência de fora do dossiê, recusa
    tudo e não muda nada."""
    apontamentos = [_parametros(r) for r in relatorio.apontamentos]
    hashes = sorted(
        {
            ref.removeprefix(_DOCUMENTO)
            for a in apontamentos
            for ref in a["refs"]
            if ref.startswith(_DOCUMENTO)
        }
    )

    @unit_of_work(timeout=timeout_s)
    async def transacao(tx: AsyncManagedTransaction) -> Gravacao:
        aberta = await (await tx.run(ABRIR_RODADA, dossie=relatorio.dossie)).single()
        if (
            aberta is not None
            and relatorio.rodada_anterior is not None
            and aberta["anterior"] != relatorio.rodada_anterior
        ):
            raise RodadaUltrapassadaError(relatorio.dossie)
        if hashes:
            conferir = await tx.run(DOCUMENTOS_FORA, dossie=relatorio.dossie, hashes=hashes)
            registro = await conferir.single()
            fora = list(registro["fora"]) if registro is not None else hashes
            if fora:
                raise EvidenciaForaDoDossieError(relatorio.dossie, fora)
        encerrar = await tx.run(
            ENCERRAR,
            dossie=relatorio.dossie,
            avaliadas=list(relatorio.avaliadas),
            rejeitadas=list(relatorio.verificacoes_rejeitadas),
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
