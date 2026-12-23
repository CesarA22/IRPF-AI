"""O que do Grafo 1 decide se o achado de uma regra do e-CAC vira apontamento (#132).

Só `CONFRONTA` e `FUNDAMENTA` aprovados geram apontamento (decisão do Maestro para a V01 e a
V08). A regra informa, em `status_grafo1`, o status de cada `CONFRONTA` que usou (o que falta no
Grafo 1 conta como `proposto`) e o da base legal: `aprovado` se a verificação tem algum
`FUNDAMENTA` aprovado, de `Dispositivo` ou `Interpretacao` aprovado, não retirado e vigente no
ano do dossiê (o mesmo filtro da base legal do motor, `consultas.VERIFICACOES`); senão,
`proposto`, e o achado fica só sinalizado. Os nós `TipoDocumento` citados nas refs o motor
resolve sozinho.
"""

from collections.abc import Sequence
from typing import LiteralString

from irpf_ai.checks.verificador.contrato import LeitorGrafo, StatusGrafo1

STATUS: LiteralString = """
MATCH (v:Verificacao:Normativo {codigo: $codigo})
OPTIONAL MATCH (d:Dossie:Contribuinte {id: $dossie})
WITH v, d.ano_calendario AS ano
RETURN COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    RETURN {tipo: td.codigo, status: coalesce(c.status, 'proposto')} AS c
  } AS confronta,
  EXISTS {
    MATCH (v)<-[r:FUNDAMENTA]-(f:Normativo)
    WHERE ano IS NOT NULL AND (f:Dispositivo OR f:Interpretacao)
      AND f.status = 'aprovado' AND r.status = 'aprovado'
      AND coalesce(f.situacao, '') <> 'retirado'
      AND coalesce(f.ano_inicio, ano) <= ano AND (f.ano_fim IS NULL OR f.ano_fim >= ano)
  } AS base_aprovada
"""

_ORDEM: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")


def _status(valor: object) -> str:
    """Status fora dos três conhecidos não comprova nada: conta como proposto."""
    return str(valor) if valor in _ORDEM else "proposto"


async def status_da_verificacao(
    leitor: LeitorGrafo, codigo: str, dossie: str, tipos: Sequence[str]
) -> tuple[StatusGrafo1, ...]:
    """Status dos `CONFRONTA` da verificação para os `tipos` usados e da base legal."""
    registros = await leitor.read(STATUS, {"codigo": codigo, "dossie": dossie}, timeout_s=10.0)
    confronta: dict[str, str] = {}
    base = False
    if registros:
        r = registros[0]
        confronta = {str(c["tipo"]): _status(c["status"]) for c in r["confronta"]}
        base = bool(r["base_aprovada"])
    vistos = {confronta.get(t, "proposto") for t in tipos} | {"aprovado" if base else "proposto"}
    return tuple(s for s in _ORDEM if s in vistos)


__all__ = ["STATUS", "status_da_verificacao"]
