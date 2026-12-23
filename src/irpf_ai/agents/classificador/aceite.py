"""Métrica de aceite do Classificador (#92): as decisões do consultor contra a proposta.

Só entram documentos decididos (``confirmado`` ou ``corrigido``). A proposta original é a do
nó, quando confirmado, ou ``tipo_proposto``/``secoes_propostas``, quando corrigido. Tudo é
comparação em código (regra 1 do produto):
- **aceite estrito:** o consultor ficou com o mesmo tipo e as mesmas seções;
- **tipo aceito:** o mesmo tipo, com as seções ajustadas ou não;
- **por seção:** recall e precisão das seções propostas contra as decididas;
- **abstenções resolvidas:** o Classificador se absteve e o consultor classificou. Não entram
  no aceite (não havia proposta), mas mostram onde falta regra.
Decisão é humana e pode errar: a métrica mede concordância, não verdade.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Decisao:
    status: str  # confirmado | corrigido | proposto | abstencao
    camada: str | None
    tipo: str | None
    secoes: frozenset[int]
    tipo_proposto: str | None
    secoes_propostas: frozenset[int]

    @property
    def decidida(self) -> bool:
        return self.status in ("confirmado", "corrigido")

    @property
    def havia_proposta(self) -> bool:
        return self.camada not in (None, "nenhuma")

    @property
    def proposta(self) -> tuple[str | None, frozenset[int]]:
        if self.status == "corrigido":
            return self.tipo_proposto, self.secoes_propostas
        return self.tipo, self.secoes


def _secoes(valor: Any) -> frozenset[int]:
    return frozenset(int(n) for n in valor or ())


def decisao(r: Mapping[str, Any]) -> Decisao:
    return Decisao(
        status=str(r["status"]),
        camada=r["camada"],
        tipo=r["tipo_codigo"],
        secoes=_secoes(r["secoes"]),
        tipo_proposto=r["tipo_proposto"],
        secoes_propostas=_secoes(r["secoes_propostas"]),
    )


@dataclass(frozen=True)
class PorSecao:
    secao: int
    decididas: int  # documentos em que o consultor ficou com a seção
    propostas: int  # documentos em que o Classificador a propôs
    acertos: int


@dataclass(frozen=True)
class Aceite:
    pendentes: int  # proposta ou abstenção sem decisão
    decididos: int
    com_proposta: int  # decididos que tinham proposta
    aceite_estrito: int
    tipo_aceito: int
    abstencoes_resolvidas: int
    por_camada: dict[str, tuple[int, int]] = field(default_factory=dict)  # camada: (estrito, n)
    por_secao: list[PorSecao] = field(default_factory=list)

    @property
    def taxa_estrita(self) -> float | None:
        return self.aceite_estrito / self.com_proposta if self.com_proposta else None

    @property
    def taxa_do_tipo(self) -> float | None:
        return self.tipo_aceito / self.com_proposta if self.com_proposta else None


def medir(decisoes: Iterable[Decisao]) -> Aceite:
    pendentes = decididos = com_proposta = estrito = tipo_ok = resolvidas = 0
    camadas: dict[str, list[int]] = {}
    decididas: Counter[int] = Counter()
    propostas: Counter[int] = Counter()
    acertos: Counter[int] = Counter()
    for d in decisoes:
        if not d.decidida:
            pendentes += 1
            continue
        decididos += 1
        if not d.havia_proposta:
            resolvidas += 1
            continue
        com_proposta += 1
        tipo_p, secoes_p = d.proposta
        mesmo_tipo = tipo_p == d.tipo
        exato = mesmo_tipo and secoes_p == d.secoes
        tipo_ok += mesmo_tipo
        estrito += exato
        par = camadas.setdefault(str(d.camada), [0, 0])
        par[0] += exato
        par[1] += 1
        decididas.update(d.secoes)
        propostas.update(secoes_p)
        if mesmo_tipo:
            acertos.update(d.secoes & secoes_p)
    secoes = sorted(set(decididas) | set(propostas))
    return Aceite(
        pendentes=pendentes,
        decididos=decididos,
        com_proposta=com_proposta,
        aceite_estrito=estrito,
        tipo_aceito=tipo_ok,
        abstencoes_resolvidas=resolvidas,
        por_camada={c: (e, n) for c, (e, n) in sorted(camadas.items())},
        por_secao=[PorSecao(s, decididas[s], propostas[s], acertos[s]) for s in secoes],
    )
