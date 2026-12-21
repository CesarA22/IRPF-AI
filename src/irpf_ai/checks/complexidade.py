"""Complexidade do contribuinte (#19): métricas determinísticas por dossiê e score ponderado.

Definições combinadas com o Garimpo (ADR 0003, #11). Toda métrica devolve o valor e as refs
dos nós contados, para a resposta citar de onde o número saiu:

- C1 `n_ativos`, `n_passivos`, `n_ativos_passivos`: itens distintos por natureza, contando
  titular e dependentes (os bens dos dependentes entram na declaração do titular).
- C2 `diversidade_tipos`: `tipo_codigo` distintos.
- C3 `naturezas_fatos`: naturezas distintas dos `FatoFiscal` do dossiê.
- C4 `jurisdicoes`: países distintos dos itens; `n_itens_exterior`: itens com país ≠ BR.
- C5 `volume_patrimonial`: soma dos saldos dos ativos em 31/12 do ano-calendário, base custo,
  dado da declaração, em BRL (na declaração, o bem no exterior também vai em reais).
- C6 `operacoes_familiares`: `FatoFiscal` ou `Movimento` cuja contraparte é pessoa física
  ligada ao mesmo dossiê ou parente (`PARENTE_DE`, em qualquer direção) de alguém dele.

Score ponderado: `Σ peso_k · valor_k / max_k` entre os dossiês, explicável termo a termo.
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

# Uma linha por dossiê, com os nós crus; as métricas são calculadas em `calcular`.
CYPHER_DADOS = """
MATCH (d:Dossie:Contribuinte)
RETURN d.id AS dossie,
  d.ano_calendario AS ano_calendario,
  COLLECT {
    MATCH (d)<-[:TITULAR_DE]-(t:PessoaFisica) RETURN t.rotulo ORDER BY t.rotulo LIMIT 1
  } AS rotulo,
  COLLECT {
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
    RETURN DISTINCT {id: i.id, tipo_codigo: i.tipo_codigo, natureza: i.natureza, pais: i.pais}
  } AS itens,
  COLLECT {
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->
          (:ItemPatrimonial {natureza: 'ativo'})-[:TEM_SALDO]->(s:Saldo)
    WHERE s.data = date({year: d.ano_calendario, month: 12, day: 31})
      AND s.base = 'custo' AND s.fonte_dado = 'declaracao' AND s.moeda = 'BRL'
    RETURN DISTINCT {id: s.id, valor: s.valor}
  } AS saldos,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal) RETURN DISTINCT {id: f.id, natureza: f.natureza}
  } AS fatos,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal)-[:CONTRAPARTE]->(cp:PessoaFisica)
    WHERE EXISTS { (cp)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }
       OR EXISTS { (cp)-[:PARENTE_DE]-(:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }
    RETURN 'FatoFiscal:' + f.id AS ref
    UNION
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(:ItemPatrimonial)
          -[:TEM_MOVIMENTO]->(m:Movimento)-[:CONTRAPARTE]->(cp:PessoaFisica)
    WHERE EXISTS { (cp)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }
       OR EXISTS { (cp)-[:PARENTE_DE]-(:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }
    RETURN 'Movimento:' + m.id AS ref
  } AS operacoes_familiares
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
    com_pais = [i for i in itens if i.get("pais") is not None]

    saldos = [s for s in _lista(linha.get("saldos")) if isinstance(s.get("valor"), int | float)]
    volume = sum((Decimal(str(s["valor"])) for s in saldos), Decimal("0")).quantize(Decimal("0.01"))
    fatos = [f for f in _lista(linha.get("fatos")) if isinstance(f.get("id"), str)]
    com_natureza = [f for f in fatos if f.get("natureza") is not None]
    familiares = linha.get("operacoes_familiares")
    ops = (
        sorted(r for r in familiares if isinstance(r, str)) if isinstance(familiares, list) else []
    )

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
        "jurisdicoes": Metrica(len({i["pais"] for i in com_pais}), refs_itens(com_pais)),
        "n_itens_exterior": Metrica(len(exterior), refs_itens(exterior)),
        "volume_patrimonial": Metrica(
            volume,
            tuple(sorted(f"Saldo:{s['id']}" for s in saldos if isinstance(s.get("id"), str))),
        ),
        "operacoes_familiares": Metrica(len(ops), tuple(ops)),
    }


def score_ponderado(
    por_dossie: Sequence[Mapping[str, Metrica]], config: ConfigComplexidade
) -> list[Decimal]:
    """`Σ peso_k · valor_k / max_k` para cada dossiê, na ordem recebida (4 casas)."""
    maximos = {
        c.id: max((Decimal(m[c.id].valor) for m in por_dossie), default=Decimal(0))
        for c in config.criterios
    }
    scores = []
    for metricas in por_dossie:
        total = Decimal(0)
        for c in config.criterios:
            if c.peso and maximos[c.id] > 0:
                total += Decimal(str(c.peso)) * Decimal(metricas[c.id].valor) / maximos[c.id]
        scores.append(total.quantize(Decimal("0.0001")))
    return scores
