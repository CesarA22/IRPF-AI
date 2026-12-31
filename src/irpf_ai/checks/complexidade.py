"""Complexidade do contribuinte (#19): métricas determinísticas por dossiê e score ponderado.

Definições combinadas com o Garimpo (ADR 0003, #11). Toda métrica devolve o valor e as refs
dos nós contados, para a resposta citar de onde o número saiu:

- C1 `n_ativos`, `n_passivos`, `n_ativos_passivos`: itens distintos por natureza, contando
  titular e dependentes (os bens dos dependentes entram na declaração do titular).
- C2 `diversidade_tipos`: `tipo_codigo` distintos.
- C3 `naturezas_fatos`: naturezas distintas dos `FatoFiscal` do dossiê.
- C4 `jurisdicoes`: países estrangeiros distintos (país ≠ BR) dos itens; `n_itens_exterior`:
  itens com país ≠ BR. Medem o mesmo eixo, então dividem o peso dele no score (#47).
- C5 `volume_patrimonial`: soma dos saldos dos ativos em 31/12 do ano-calendário, base custo,
  dado da declaração, em BRL (na declaração, o bem no exterior também vai em reais).
- C6 `operacoes_familiares`: eventos (`FatoFiscal` ou `Movimento`) cuja contraparte é pessoa
  física ligada ao mesmo dossiê ou parente (`PARENTE_DE`, em qualquer direção) de alguém dele.
  O mesmo evento registrado nos dois (ex.: doação de quotas, na ficha de doações e na baixa do
  bem) conta uma vez: a chave é (contraparte, data). As refs dos dois registros ficam.

Score ponderado: `Σ peso_k · norm_k(valor)` entre os dossiês, explicável termo a termo, com
`norm = valor / máximo` (escala linear) ou `log10(1 + valor) / log10(1 + máximo)` (escala log,
para métricas de cauda pesada como o volume em R$).
Critérios e pesos ficam em `complexidade.yaml`, que o escritório itera; a `versao` dele vai
para a auditoria. As contas são em `Decimal`, nunca no LLM (regra de produto 1).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from irpf_ai.checks.escopo import (
    DOSSIE_EM_ANALISE,
    DOSSIE_SINTETICO,
    ITEM_DO_DOSSIE,
    MOVIMENTO_NO_ANO,
)

UnidadeMetrica = Literal["quantidade", "BRL"]

METRICAS: dict[str, UnidadeMetrica] = {
    "n_ativos_passivos": "quantidade",
    "n_ativos": "quantidade",
    "n_passivos": "quantidade",
    "diversidade_tipos": "quantidade",
    "naturezas_fatos": "quantidade",
    "jurisdicoes": "quantidade",
    "n_itens_exterior": "quantidade",
    "volume_patrimonial": "BRL",
    "operacoes_familiares": "quantidade",
}

CONFIG_PADRAO = Path(__file__).with_name("complexidade.yaml")


class Criterio(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    nome: str
    descricao: str
    peso: float = Field(ge=0)
    escala: Literal["linear", "log"] = "linear"

    @property
    def unidade(self) -> UnidadeMetrica:
        return METRICAS[self.id]


class ConfigComplexidade(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    versao: str = Field(min_length=1)
    criterios: list[Criterio] = Field(min_length=1)

    @model_validator(mode="after")
    def _ids(self) -> "ConfigComplexidade":
        ids = [c.id for c in self.criterios]
        if len(set(ids)) != len(ids):
            msg = "critério repetido"
            raise ValueError(msg)
        if desconhecidos := sorted(set(ids) - METRICAS.keys()):
            msg = f"critério sem métrica implementada: {desconhecidos}"
            raise ValueError(msg)
        return self

    def criterio(self, termo: str) -> Criterio | None:
        """Por id exato ou pelo nome, sem diferenciar maiúsculas."""
        alvo = termo.strip().lower()
        return next(
            (c for c in self.criterios if alvo in (c.id, c.nome.lower())),
            None,
        )


@lru_cache(maxsize=4)
def carregar_config(caminho: Path = CONFIG_PADRAO) -> ConfigComplexidade:
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    return ConfigComplexidade.model_validate(dados)


# ---------------------------------------------------------------------- dados por dossiê

# A complexidade mede o dossiê pela DECLARAÇÃO (a referência), como o volume patrimonial já
# faz com o Saldo: fato extraído de documento (`fonte_dado = 'documento'`, carga do Extrator,
# #91) não muda C3 nem C6. Fato sem `fonte_dado` (declaração do #80 e dossiês sintéticos)
# conta como declaração.
FATO_DA_DECLARACAO = "coalesce(f.fonte_dado, 'declaracao') = 'declaracao'"

# Uma linha por dossiê, com os nós crus; as métricas são calculadas em `calcular`.
CYPHER_DADOS = f"""
MATCH (d:Dossie:Contribuinte)
WHERE {DOSSIE_EM_ANALISE}
RETURN d.id AS dossie,
  d.ano_calendario AS ano_calendario,
  {DOSSIE_SINTETICO} AS sintetico,
  COLLECT {{
    MATCH (d)<-[:TITULAR_DE]-(t:PessoaFisica) RETURN t.rotulo ORDER BY t.rotulo LIMIT 1
  }} AS rotulo,
  COLLECT {{
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
    WHERE {ITEM_DO_DOSSIE}
    RETURN DISTINCT {{id: i.id, tipo_codigo: i.tipo_codigo, natureza: i.natureza, pais: i.pais}}
  }} AS itens,
  COLLECT {{
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->
          (i:ItemPatrimonial {{natureza: 'ativo'}})-[:TEM_SALDO]->(s:Saldo)
    WHERE {ITEM_DO_DOSSIE} AND s.data = date({{year: d.ano_calendario, month: 12, day: 31}})
      AND s.base = 'custo' AND s.fonte_dado = 'declaracao' AND s.moeda = 'BRL'
    RETURN DISTINCT {{id: s.id, valor: s.valor}}
  }} AS saldos,
  COLLECT {{
    MATCH (d)-[:CONTEM]->(f:FatoFiscal) WHERE {FATO_DA_DECLARACAO}
    RETURN DISTINCT {{id: f.id, natureza: f.natureza}}
  }} AS fatos,
  COLLECT {{
    MATCH (d)-[:CONTEM]->(f:FatoFiscal)-[:CONTRAPARTE]->(cp:PessoaFisica)
    WHERE {FATO_DA_DECLARACAO}
      AND (EXISTS {{ (cp)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }}
       OR EXISTS {{ (cp)-[:PARENTE_DE]-(:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }})
    RETURN {{ref: 'FatoFiscal:' + f.id, contraparte: cp.id_pseudonimo,
            data: toString(f.data_pagamento)}} AS op
    UNION
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
          -[:TEM_MOVIMENTO]->(m:Movimento)-[:CONTRAPARTE]->(cp:PessoaFisica)
    WHERE {ITEM_DO_DOSSIE} AND {MOVIMENTO_NO_ANO} AND (EXISTS {{ (cp)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }}
       OR EXISTS {{ (cp)-[:PARENTE_DE]-(:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }})
    RETURN {{ref: 'Movimento:' + m.id, contraparte: cp.id_pseudonimo,
            data: toString(m.data)}} AS op
  }} AS operacoes_familiares
ORDER BY dossie
"""


@dataclass(frozen=True, slots=True)
class Metrica:
    valor: int | Decimal
    refs: tuple[str, ...]


def _lista(valor: JsonValue) -> list[dict[str, JsonValue]]:
    if not isinstance(valor, list):
        return []
    return [v for v in valor if isinstance(v, dict)]


def calcular(linha: Mapping[str, JsonValue]) -> dict[str, Metrica]:
    """Métricas de um dossiê a partir de uma linha de `CYPHER_DADOS`."""
    itens = [i for i in _lista(linha.get("itens")) if isinstance(i.get("id"), str)]

    def refs_itens(selecionados: Sequence[Mapping[str, JsonValue]]) -> tuple[str, ...]:
        return tuple(sorted(f"ItemPatrimonial:{i['id']}" for i in selecionados))

    ativos = [i for i in itens if i.get("natureza") == "ativo"]
    passivos = [i for i in itens if i.get("natureza") == "passivo"]
    exterior = [i for i in itens if i.get("pais") not in (None, "BR")]

    saldos = [s for s in _lista(linha.get("saldos")) if isinstance(s.get("valor"), int | float)]
    volume = sum((Decimal(str(s["valor"])) for s in saldos), Decimal("0")).quantize(Decimal("0.01"))
    fatos = [f for f in _lista(linha.get("fatos")) if isinstance(f.get("id"), str)]
    com_natureza = [f for f in fatos if f.get("natureza") is not None]
    # Um evento por (contraparte, data); sem data, cada registro é um evento.
    eventos: dict[tuple[str, str], list[str]] = {}
    for op in _lista(linha.get("operacoes_familiares")):
        ref = op.get("ref")
        if not isinstance(ref, str):
            continue
        contraparte, data = op.get("contraparte"), op.get("data")
        if isinstance(contraparte, str) and isinstance(data, str):
            chave = (contraparte, data)
        else:
            chave = (ref, "")
        eventos.setdefault(chave, []).append(ref)
    refs_ops = tuple(sorted(r for refs in eventos.values() for r in refs))

    return {
        "n_ativos_passivos": Metrica(len(ativos) + len(passivos), refs_itens(ativos + passivos)),
        "n_ativos": Metrica(len(ativos), refs_itens(ativos)),
        "n_passivos": Metrica(len(passivos), refs_itens(passivos)),
        "diversidade_tipos": Metrica(
            len({i.get("tipo_codigo") for i in itens if i.get("tipo_codigo")}), refs_itens(itens)
        ),
        "naturezas_fatos": Metrica(
            len({f["natureza"] for f in com_natureza}),
            tuple(sorted(f"FatoFiscal:{f['id']}" for f in com_natureza)),
        ),
        "jurisdicoes": Metrica(len({i["pais"] for i in exterior}), refs_itens(exterior)),
        "n_itens_exterior": Metrica(len(exterior), refs_itens(exterior)),
        "volume_patrimonial": Metrica(
            volume,
            tuple(sorted(f"Saldo:{s['id']}" for s in saldos if isinstance(s.get("id"), str))),
        ),
        "operacoes_familiares": Metrica(len(eventos), refs_ops),
    }


def score_ponderado(
    por_dossie: Sequence[Mapping[str, Metrica]], config: ConfigComplexidade
) -> list[Decimal]:
    """`Σ peso_k · norm_k(valor)` para cada dossiê, na ordem recebida (4 casas)."""
    maximos = {
        c.id: max((Decimal(m[c.id].valor) for m in por_dossie), default=Decimal(0))
        for c in config.criterios
    }
    scores = []
    for metricas in por_dossie:
        total = Decimal(0)
        for c in config.criterios:
            if c.peso and maximos[c.id] > 0:
                termo = normalizar(Decimal(metricas[c.id].valor), maximos[c.id], c.escala)
                total += Decimal(str(c.peso)) * termo
        scores.append(total.quantize(Decimal("0.0001")))
    return scores


def normalizar(valor: Decimal, maximo: Decimal, escala: Literal["linear", "log"]) -> Decimal:
    """Valor em [0, 1] relativo ao maior entre os dossiês (`maximo` > 0)."""
    if escala == "log":
        # log10 do Decimal é corretamente arredondado: determinístico entre máquinas.
        return (valor + 1).log10() / (maximo + 1).log10()
    return valor / maximo
