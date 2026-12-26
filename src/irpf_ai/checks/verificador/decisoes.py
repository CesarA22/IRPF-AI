"""Leitura dos apontamentos do Verificador e decisão humana sobre eles (#132, parte 2).

- **Listar**: os apontamentos de um dossiê, com as refs, a base legal, os valores comparados
  e os documentos de `FUNDAMENTADO_EM`; por padrão, só os vigentes.
- **Decidir**: o consultor confirma ou descarta um apontamento vigente, com motivo
  (`confirmado_por` é o usuário da sessão). A decisão fica no nó e nenhuma rodada a
  sobrescreve (`apontamentos.GRAVAR` só a cria como `aberto`). O de um apontamento encerrado
  não se decide: o documento já chegou ou o dado mudou.
- **Precisão**: por verificação, confirmados sobre decididos. É a métrica da proposta para
  os apontamentos (os abertos não contam).
"""

from collections.abc import Iterable, Mapping
from typing import Any, Literal, LiteralString

from pydantic import BaseModel, ConfigDict

from irpf_ai.checks.verificador.contrato import ATENCAO
from irpf_ai.graph.client import GraphClient

Decisao = Literal["confirmado", "descartado"]

LISTAR: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN d.id AS dossie, COLLECT {
  MATCH (d)-[:TEM_APONTAMENTO]->(a:Apontamento)
  WHERE a.vigente OR NOT $so_vigentes
  RETURN a {
    .id, .verificacao_codigo, .alvo, .situacao, .explicacao, .refs, .base_legal,
    base_legal_pendente: coalesce(a.base_legal_pendente, size(coalesce(a.base_legal, [])) = 0),
    base_legal_proposta: coalesce(a.base_legal_proposta, []),
    .valores_json, .versao_carga, .versao_regra, .vigente, .motivo_encerramento, .decisao,
    .motivo_decisao, .confirmado_por,
    encerrado_em: toString(a.encerrado_em), decidido_em: toString(a.decidido_em),
    atualizado_em: toString(a.atualizado_em),
    documentos: COLLECT {
      MATCH (a)-[:FUNDAMENTADO_EM]->(doc:Documento) RETURN doc.hash ORDER BY doc.hash
    }
  } AS apontamento
  ORDER BY apontamento.verificacao_codigo, apontamento.alvo
} AS apontamentos
"""

# Só o apontamento vigente recebe a decisão; o resto volta como está, para a API dizer o porquê.
# O SET/REMOVE vazio trava o nó para escrita ANTES de ler a vigência: um ENCERRAR concorrente
# termina primeiro e a leitura já vê o encerrado. Sem a trava, a vigência lida antes de esperar
# deixava gravar a decisão num apontamento que acabou de ser encerrado.
DECIDIR: LiteralString = """
MATCH (a:Apontamento:Contribuinte {id: $id})
SET a._trava_decisao = true
REMOVE a._trava_decisao
WITH a, coalesce(a.vigente, false) AS vigente
FOREACH (_ IN CASE WHEN vigente THEN [1] ELSE [] END |
  SET a.decisao = $decisao, a.motivo_decisao = $motivo, a.confirmado_por = $usuario,
      a.decidido_em = datetime())
RETURN vigente, a.decisao AS decisao
"""

DECISOES: LiteralString = """
MATCH (:Dossie:Contribuinte)-[:TEM_APONTAMENTO]->(a:Apontamento)
RETURN a.verificacao_codigo AS verificacao, a.decisao AS decisao, a.vigente AS vigente,
  a.situacao AS situacao
"""


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Atencao(_Modelo):
    """Os apontamentos `sinalizado` (ADR 0014), contados à parte: ficam FORA da precisão de
    pendências e divergências. `cientes` são os confirmados pelo consultor."""

    cientes: int = 0
    descartados: int = 0
    abertos: int = 0


class PrecisaoDaVerificacao(_Modelo):
    verificacao: str
    confirmados: int
    descartados: int
    abertos: int  # vigentes sem decisão
    precisao: float | None  # confirmados / (confirmados + descartados); sem decisão, nula
    atencao: Atencao = Atencao()


class Precisao(_Modelo):
    confirmados: int
    descartados: int
    abertos: int
    precisao: float | None
    por_verificacao: tuple[PrecisaoDaVerificacao, ...]
    atencao: Atencao = Atencao()


async def listar(
    cliente: GraphClient, dossie: str, *, so_vigentes: bool = True, timeout_s: float = 10.0
) -> list[dict[str, Any]] | None:
    """Os apontamentos do dossiê, ou None se o dossiê não existe."""
    registros = await cliente.read(
        LISTAR, {"dossie": dossie, "so_vigentes": so_vigentes}, timeout_s=timeout_s
    )
    if not registros:
        return None
    return [dict(a) for a in registros[0]["apontamentos"]]


async def decidir(
    cliente: GraphClient,
    apontamento: str,
    decisao: Decisao,
    motivo: str | None,
    usuario: str,
    *,
    timeout_s: float = 10.0,
) -> tuple[bool, str] | None:
    """(decidiu, decisão atual), ou None se o apontamento não existe. Não decide o
    apontamento encerrado (decidiu = False)."""
    registros = await cliente.write(
        DECIDIR,
        {"id": apontamento, "decisao": decisao, "motivo": motivo, "usuario": usuario},
        timeout_s=timeout_s,
    )
    if not registros:
        return None
    return bool(registros[0]["vigente"]), str(registros[0]["decisao"])


def _taxa(confirmados: int, descartados: int) -> float | None:
    decididos = confirmados + descartados
    return round(confirmados / decididos, 4) if decididos else None


def medir(linhas: Iterable[Mapping[str, Any]]) -> Precisao:
    """A precisão por verificação sobre as decisões gravadas. O `sinalizado` (ADR 0014) não é
    pendência: fica fora da precisão e é contado à parte, em `atencao`."""
    contagem: dict[str, list[int]] = {}
    atencao: dict[str, list[int]] = {}
    for r in linhas:
        coluna = {"confirmado": 0, "descartado": 1}.get(r["decisao"], 2 if r["vigente"] else None)
        if coluna is None:  # encerrado sem decisão: fora da medida, nem a verificação aparece
            continue
        destino = atencao if r.get("situacao") == ATENCAO else contagem
        destino.setdefault(str(r["verificacao"]), [0, 0, 0])[coluna] += 1
        contagem.setdefault(str(r["verificacao"]), [0, 0, 0])
    por = tuple(
        PrecisaoDaVerificacao(
            verificacao=v, confirmados=c, descartados=d, abertos=a, precisao=_taxa(c, d),
            atencao=Atencao(**dict(zip(("cientes", "descartados", "abertos"),
                                       atencao.get(v, [0, 0, 0]), strict=True))),
        )
        for v, (c, d, a) in sorted(contagem.items())
    )  # fmt: skip
    total = [sum(x[i] for x in atencao.values()) for i in range(3)]
    confirmados = sum(p.confirmados for p in por)
    descartados = sum(p.descartados for p in por)
    return Precisao(
        confirmados=confirmados,
        descartados=descartados,
        abertos=sum(p.abertos for p in por),
        precisao=_taxa(confirmados, descartados),
        por_verificacao=por,
        atencao=Atencao(cientes=total[0], descartados=total[1], abertos=total[2]),
    )


async def precisao(cliente: GraphClient, *, timeout_s: float = 10.0) -> Precisao:
    return medir(await cliente.read(DECISOES, timeout_s=timeout_s))


__all__ = ["DECIDIR", "LISTAR", "Decisao", "Precisao", "decidir", "listar", "medir", "precisao"]
