"""Peças comuns das ferramentas: leitura tipada das linhas e montagem de valores citados."""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, JsonValue

from irpf_ai.agents.answer.routes.tools import Fato, ValorCitado, fmt_int, lista_pt, plural

MAX_REFS = 50  # refs de nós agregados por linha (a contagem continua exata)
MAX_NOMES = 10  # nomes listados por extenso numa frase


class Params(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def txt(v: JsonValue) -> str:
    return "" if v is None else str(v)


def inteiro(v: JsonValue) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def ano_lido(v: JsonValue) -> int | None:
    """O ano que o nó traz. Ausente continua ausente: nunca vira zero."""
    return inteiro(v) or None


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


def fato_do_total(
    consulta: str, inicio: str, unidade: tuple[str, str], status: Sequence[JsonValue], fim: str = ""
) -> Fato:
    """O total de uma lista (substantivo feminino), contado em código, com um status por linha.

    Abre as listas longas: sem ele, a explicação inventava o total, e a frase reprovava (#209).
    A contagem inclui as linhas propostas, então é sinalizada como elas."""
    propostas = sum(1 for s in status if sinal(s))
    valores = [
        valor_citado(consulta, None, "contagem(linhas)", fmt_int(len(status)), "quantidade",
                     consulta)
    ]  # fmt: skip
    ressalva = ""
    if propostas:
        rotulo = plural(propostas, "proposta, ainda não aprovada", "propostas, ainda não aprovadas")
        ressalva = f" ({rotulo})"
        valores.append(valor_citado(consulta, None, "contagem(status = proposto)",
                                    fmt_int(propostas), "quantidade", consulta))  # fmt: skip
    return Fato(
        texto=f"{inicio} {plural(len(status), *unidade)}{fim}{ressalva}.",
        citacoes=[consulta], valores=valores, sinalizacoes=[PROPOSTO] if propostas else [],
    )  # fmt: skip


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
