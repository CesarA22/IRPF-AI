"""Interpretação de robots.txt com curingas (``*`` e ``$``), como no RFC 9309.

O ``urllib.robotparser`` da biblioteca padrão ignora curingas, e o robots.txt do gov.br usa.
Regra vencedora: o padrão mais longo que casa; empate entre Allow e Disallow favorece Allow.
"""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Regra:
    permitir: bool
    padrao: str
    _regex: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        ancorado = self.padrao.endswith("$")
        corpo = self.padrao[:-1] if ancorado else self.padrao
        regex = ".*".join(re.escape(p) for p in corpo.split("*"))
        object.__setattr__(self, "_regex", re.compile(regex + ("$" if ancorado else "")))

    def casa(self, caminho: str) -> bool:
        return self._regex.match(caminho) is not None


@dataclass
class _Grupo:
    agentes: list[str] = field(default_factory=list)
    regras: list[Regra] = field(default_factory=list)
    crawl_delay: float | None = None


@dataclass
class Robots:
    regras: list[Regra]
    crawl_delay: float | None = None

    @classmethod
    def permitir_tudo(cls) -> Robots:
        return cls(regras=[])

    @classmethod
    def interpretar(cls, texto: str, user_agent: str) -> Robots:
        grupos: list[_Grupo] = []
        atual: _Grupo | None = None
        lendo_agentes = False
        for bruta in texto.splitlines():
            linha = bruta.split("#", 1)[0].strip()
            if ":" not in linha:
                continue
            chave, valor = (p.strip() for p in linha.split(":", 1))
            chave = chave.lower()
            if chave == "user-agent":
                if atual is None or not lendo_agentes:
                    atual = _Grupo()
                    grupos.append(atual)
                atual.agentes.append(valor.lower())
                lendo_agentes = True
                continue
            if atual is None:
                continue
            lendo_agentes = False
            if chave in ("allow", "disallow") and valor:
                atual.regras.append(Regra(permitir=chave == "allow", padrao=valor))
            elif chave == "crawl-delay":
                with suppress(ValueError):
                    atual.crawl_delay = float(valor)

        produto = user_agent.split("/", 1)[0].strip().lower()
        especificos = [g for g in grupos if any(a != "*" and a in produto for a in g.agentes)]
        escolhidos = especificos or [g for g in grupos if "*" in g.agentes]
        regras = [r for g in escolhidos for r in g.regras]
        atrasos = [g.crawl_delay for g in escolhidos if g.crawl_delay is not None]
        return cls(regras=regras, crawl_delay=max(atrasos) if atrasos else None)

    def permite(self, url: str) -> bool:
        partes = urlsplit(url)
        caminho = (partes.path or "/") + (f"?{partes.query}" if partes.query else "")
        melhor: Regra | None = None
        for regra in self.regras:
            if not regra.casa(caminho):
                continue
            if (
                melhor is None
                or len(regra.padrao) > len(melhor.padrao)
                or (len(regra.padrao) == len(melhor.padrao) and regra.permitir)
            ):
                melhor = regra
        return melhor is None or melhor.permitir
