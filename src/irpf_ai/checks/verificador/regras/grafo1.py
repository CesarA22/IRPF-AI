"""Status dos elementos ESTRUTURAIS do Grafo 1 que uma regra do e-CAC usa (#132).

Decisão do Maestro: os elementos estruturais da verificação (`Verificacao`, `CONFRONTA`,
`EXIGE`, `TipoItem`, `TipoDocumento`) precisam estar aprovados para o achado virar
apontamento. A base legal (`FUNDAMENTA`) NÃO é pré-condição: sem vínculo aprovado, o
apontamento sai normal, com a base legal pendente (o motor marca).

Aqui a regra informa, em `status_grafo1`, o status de cada `CONFRONTA` que usou; o que falta
no Grafo 1 conta como `proposto`. A `Verificacao` e os nós `TipoDocumento` citados nas refs o
motor resolve sozinho. Quando o motor assumir também o `CONFRONTA` (Sinapse), este módulo sai.
"""

from collections.abc import Sequence
from typing import LiteralString

from irpf_ai.checks.verificador.contrato import LeitorGrafo, StatusGrafo1

STATUS: LiteralString = """
MATCH (v:Verificacao:Normativo {codigo: $codigo})
RETURN COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    RETURN {tipo: td.codigo, status: coalesce(c.status, 'proposto')} AS c
  } AS confronta
"""

_ORDEM: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")


def _status(valor: object) -> str:
    """Status fora dos três conhecidos não comprova nada: conta como proposto."""
    return str(valor) if valor in _ORDEM else "proposto"


async def status_da_verificacao(
    leitor: LeitorGrafo, codigo: str, tipos: Sequence[str]
) -> tuple[StatusGrafo1, ...]:
    """Status dos `CONFRONTA` da verificação para os `tipos` que a regra usou."""
    registros = await leitor.read(STATUS, {"codigo": codigo}, timeout_s=10.0)
    confronta: dict[str, str] = {}
    if registros:
        confronta = {str(c["tipo"]): _status(c["status"]) for c in registros[0]["confronta"]}
    vistos = {confronta.get(t, "proposto") for t in tipos} or {"proposto"}
    return tuple(s for s in _ORDEM if s in vistos)


__all__ = ["STATUS", "status_da_verificacao"]
