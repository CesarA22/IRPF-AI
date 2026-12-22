"""Contexto recuperado: resultados de consulta (`Consulta:<n>`) e itens citáveis por ref.

ADR 0002, seção 3. Toda evidência que o agente usa vira um item com ref estável. O status
(`aprovado`/`proposto`/`rejeitado`) e a origem dos nós do Grafo 1 não vêm da consulta que os
recuperou: `resolver_refs` busca os dois, junto das propriedades citáveis, numa única ida ao
banco. Nó do Grafo 1 sem status conta como `proposto` (sinalizado, nunca aprovado). O Grafo 2
não tem ciclo de aprovação: status e origem ficam `None`.
"""

import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal, LiteralString, Protocol

from neo4j import Record
from neo4j.time import Date, DateTime, Duration, Time
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from irpf_ai.agents.answer.schema import CONSULTA, ROTULOS, make_ref, parse_ref

Rota = Literal["ferramenta", "text2cypher", "vetorial"]
Status = Literal["aprovado", "proposto", "rejeitado"]


class GraphReader(Protocol):
    """O que o agente precisa do grafo. `GraphClient` (#4) satisfaz sem adaptador."""

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]: ...


def para_json(valor: object) -> JsonValue:
    """Valor do driver para JSON estável: datas em ISO, listas e mapas recursivos."""
    match valor:
        case None | bool() | int() | float() | str():
            return valor
        case Date() | DateTime() | Time():
            return valor.iso_format()
        case Duration():
            return str(valor)
        case Mapping():
            return {str(k): para_json(v) for k, v in valor.items()}
        case list() | tuple():
            return [para_json(v) for v in valor]
    msg = f"tipo sem conversão para JSON: {type(valor).__name__}"
    raise TypeError(msg)


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Consulta(_Modelo):
    """Resultado de uma consulta: item de contexto `Consulta:<n>`, citável e auditável.

    `linhas` são as que fundamentam a resposta. Se a ferramenta filtrou ou calculou em código
    depois do Cypher, `filtros` e `derivacao` dizem o quê (vão para `QueryRun` no contrato).
    `refs_por_linha[i]` são os nós da linha i (inclusive os agregados, até o limite).
    """

    ref: str
    rota: Rota
    ferramenta: str | None = None
    cypher: str
    params: dict[str, JsonValue] = Field(default_factory=dict)
    filtros: dict[str, JsonValue] = Field(default_factory=dict)
    derivacao: str | None = None
    linhas: list[dict[str, JsonValue]] = Field(default_factory=list)
    refs_por_linha: list[list[str]] = Field(default_factory=list)
    truncado: bool = False
    latency_ms: float = 0.0


class Consultas:
    """Numera e guarda as consultas de UMA requisição (`Consulta:1`, `Consulta:2`, ...)."""

    def __init__(self, grafo: GraphReader, *, timeout_s: float) -> None:
        self.grafo = grafo
        self.timeout_s = timeout_s
        self.itens: list[Consulta] = []

    async def ler(
        self, cypher: LiteralString, params: Mapping[str, object] | None = None
    ) -> tuple[list[dict[str, JsonValue]], float]:
        """Roda uma leitura e devolve as linhas já em JSON e a latência em ms."""
        inicio = time.perf_counter()
        registros = await self.grafo.read(cypher, dict(params or {}), timeout_s=self.timeout_s)
        linhas = [{k: para_json(v) for k, v in r.data().items()} for r in registros]
        return linhas, round((time.perf_counter() - inicio) * 1000, 1)

    def registrar(
        self,
        *,
        rota: Rota,
        ferramenta: str | None,
        cypher: str,
        params: Mapping[str, object],
        linhas: Sequence[Mapping[str, JsonValue]],
        refs_por_linha: Sequence[Sequence[str]],
        latency_ms: float,
        filtros: Mapping[str, JsonValue] | None = None,
        derivacao: str | None = None,
        truncado: bool = False,
    ) -> Consulta:
        consulta = Consulta(
            ref=make_ref(CONSULTA, len(self.itens) + 1),
            rota=rota,
            ferramenta=ferramenta,
            cypher=cypher,
            params={k: para_json(v) for k, v in params.items()},
            filtros=dict(filtros or {}),
            derivacao=derivacao,
            linhas=[dict(linha) for linha in linhas],
            refs_por_linha=[list(refs) for refs in refs_por_linha],
            truncado=truncado,
            latency_ms=latency_ms,
        )
        self.itens.append(consulta)
        return consulta


class ContextItem(_Modelo):
    """Nó citável já resolvido. `status`/`origem` só existem no Grafo 1."""

    ref: str
    label: str
    props: dict[str, JsonValue] = Field(default_factory=dict)
    status: Status | None = None
    origem: str | None = None
    texto: str | None = None
    f_recuperacao: float = 1.0


def _ramo(label: str, indice: int) -> str:
    rotulo = ROTULOS[label]
    if rotulo.grafo == "normativo":
        # Sem status no Grafo 1 = ainda não aprovado: conta como proposto (sinalizado), nunca
        # como "sem ciclo de aprovação" (None), que é só do Grafo 2 e de `Consulta:<n>`.
        status = "coalesce(n.status, 'proposto') AS status, n.origem AS origem"
    else:
        # Dossie tem `status` de fluxo de trabalho, que não é status de aprovação.
        status = "null AS status, null AS origem"
    return (
        f"UNWIND $k{indice} AS k MATCH (n:{label} {{{rotulo.chave}: k}}) "
        f"RETURN '{label}' AS label, k AS chave, {status}, "
        # Só as chaves que o nó tem, filtradas pela whitelist: sem aviso de propriedade
        # inexistente no log do driver e sem trazer `embedding`.
        f"[p IN keys(n) WHERE p IN $p{indice} | [p, n[p]]] AS props"
    )


async def resolver_refs(
    grafo: GraphReader, refs: Iterable[str], *, timeout_s: float
) -> dict[str, ContextItem]:
    """Resolve status, origem e propriedades citáveis de todas as refs numa só consulta.

    `Consulta:<n>` não é nó e fica de fora. Ref sem nó correspondente não volta: quem chamou
    trata como citação inválida. Labels e propriedades vêm de `ROTULOS` (constantes nossas),
    nunca de entrada; as chaves vão como parâmetro.
    """
    por_label: dict[str, set[str | int]] = defaultdict(set)
    for ref in refs:
        label, chave = parse_ref(ref)
        if label != CONSULTA:
            por_label[label].add(chave)
    if not por_label:
        return {}
    labels = sorted(por_label)
    cypher = " UNION ALL ".join(_ramo(label, i) for i, label in enumerate(labels))
    params: dict[str, list[str | int]] = {}
    for i, label in enumerate(labels):
        params[f"k{i}"] = sorted(por_label[label], key=str)
        params[f"p{i}"] = list(ROTULOS[label].propriedades)
    registros = await grafo.read(cypher, params, timeout_s=timeout_s)
    itens: dict[str, ContextItem] = {}
    for r in registros:
        ref = make_ref(r["label"], r["chave"])
        props = {str(k): para_json(v) for k, v in (r["props"] or []) if v is not None}
        texto = props.get("texto")
        itens[ref] = ContextItem(
            ref=ref,
            label=r["label"],
            props=props,
            status=r["status"],
            origem=r["origem"],
            texto=texto if isinstance(texto, str) else None,
        )
    return itens
