"""Peças comuns das ferramentas: leitura tipada das linhas e montagem de valores citados."""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, JsonValue

from irpf_ai.agents.answer.routes.tools import ValorCitado, fmt_int, lista_pt

MAX_REFS = 50  # refs de nós agregados por linha (a contagem continua exata)
MAX_NOMES = 10  # nomes listados por extenso numa frase


class Params(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def txt(v: JsonValue) -> str:
    return "" if v is None else str(v)


def inteiro(v: JsonValue) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def strs(v: JsonValue) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


PROPOSTO = "proposto"
REFS_TRUNCADAS = "refs_truncadas"  # sinalização: a contagem é exata, as refs foram cortadas


def sinal(*status: JsonValue) -> list[str]:
    """`proposto` se algum componente (nó ou relação do Grafo 1) não está aprovado.

    Status ausente conta como proposto: o Cypher já projeta `coalesce(..., 'proposto')`, e
    aqui fica a segunda barreira.
    """
    return [PROPOSTO] if any(s is None or s == PROPOSTO for s in status) else []


def status_efetivo(*status: JsonValue) -> str:
    """`aprovado` só quando todos os componentes estão aprovados."""
    return PROPOSTO if sinal(*status) else "aprovado"


def valor_citado(
    consulta: str, linha: int | None, campo: str, valor: str, unidade: Any, entidade: str
) -> ValorCitado:
    return ValorCitado(
        valor=valor, ref=consulta, linha=linha, campo=campo, unidade=unidade, entidade=entidade
    )


def nomes(itens: Sequence[str]) -> str:
    """Até MAX_NOMES por extenso; o resto vira "e mais N"."""
    if len(itens) <= MAX_NOMES:
        return lista_pt(list(itens))
    return ", ".join(itens[:MAX_NOMES]) + f" e mais {fmt_int(len(itens) - MAX_NOMES)}"


NAO_REJEITADO = "coalesce({v}.status, 'proposto') <> 'rejeitado'"


def dicts(v: JsonValue) -> list[dict[str, JsonValue]]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def pares(v: JsonValue) -> list[tuple[str, str]]:
    pares = [(txt(x[0]), txt(x[1])) for x in v if isinstance(x, list) and len(x) == 2] if (
        isinstance(v, list)
    ) else []  # fmt: skip
    return sorted(pares)
