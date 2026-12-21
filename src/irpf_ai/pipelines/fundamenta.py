"""FUNDAMENTA manual (curadoria do Garimpo) para a demo: verificação ← dispositivos públicos.

Cada vínculo ``(Dispositivo)-[:FUNDAMENTA]->(Verificacao)`` entra com ``origem=manual``,
``status=proposto`` e ``curador=garimpo``: falta a validação do especialista, e o selo de
"proposto" aparece nas respostas. O escritório aprova ou rejeita vínculo por vínculo a partir
do relatório gerado do grafo (``markdown_aprovacao``).

Regras (Maestro, 21/12): no máximo 3 dispositivos por verificação; só fontes públicas da
Receita (ids ``rfb:``, URL em www.gov.br/receitafederal); cada vínculo com a URL do
dispositivo e uma justificativa de uma linha. Nada derivado do Treinamento.

Dispositivo e Verificacao são de outras cargas (#10 e seed do #9): só referenciados, com
guarda que aborta se faltarem; a relação tem dono (``carga = curadoria-fundamenta``) e não
toma um FUNDAMENTA de outra carga.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from irpf_ai.pipelines.carga import (
    Comando,
    Ponta,
    Rel,
    comandos_merge,
    guardas_existencia,
    plano,
)

ARQUIVO_PADRAO = Path("data/seed/curadoria/fundamenta.yaml")
CARGA = "curadoria-fundamenta"
CONTROLE = "curadoria-fundamenta"
MAXIMO_POR_VERIFICACAO = 3
_URL_PUBLICA = r"^https://www\.gov\.br/receitafederal/"


class Vinculo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    verificacao: str = Field(pattern=r"^V(0[1-9]|1[0-5])$")
    dispositivo: str = Field(pattern=r"^rfb:")  # só fonte pública da Receita
    url: str = Field(pattern=_URL_PUBLICA)
    justificativa: str = Field(min_length=10, max_length=200, pattern=r"^[^\n]+$")


class Curadoria(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    vinculos: list[Vinculo]

    @model_validator(mode="after")
    def _regras(self) -> Curadoria:
        pares = [(v.verificacao, v.dispositivo) for v in self.vinculos]
        if len(set(pares)) != len(pares):
            raise ValueError("vínculo repetido")
        excesso = {
            v: n for v, n in Counter(p[0] for p in pares).items() if n > MAXIMO_POR_VERIFICACAO
        }
        if excesso:
            raise ValueError(f"mais de {MAXIMO_POR_VERIFICACAO} dispositivos: {excesso}")
        return self


def carregar(caminho: Path = ARQUIVO_PADRAO) -> Curadoria:
    return Curadoria.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")))


def versao_carga(c: Curadoria) -> str:
    conteudo = json.dumps(c.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return "fund-" + hashlib.sha256(conteudo.encode()).hexdigest()[:12]


def plano_fundamenta(c: Curadoria, ambiente: str) -> dict[str, Any]:
    rels = [
        Rel(
            "FUNDAMENTA",
            ("Dispositivo", v.dispositivo),
            ("Verificacao", v.verificacao),
            {
                "origem": "manual",
                "status": "proposto",
                "curador": "garimpo",
                "url": v.url,
                "justificativa": v.justificativa,
                "carga": CARGA,
            },
        )
        for v in c.vinculos
    ]
    externos: list[Ponta] = sorted({p for r in rels for p in (r.de, r.para)}, key=str)
    varredura = [
        Comando(
            "MATCH (:Dispositivo)-[r:FUNDAMENTA]->(:Verificacao) WHERE r.carga = $carga "
            "AND r.versao_carga <> $versao_carga DELETE r",
            {"carga": CARGA},
        )
    ]
    return plano(
        comandos_merge([], rels, extras={}, substituir=False, externos=externos, dono=CARGA),
        ambiente=ambiente,
        versao_carga=versao_carga(c),
        controle=CONTROLE,
        antes=guardas_existencia(externos),
        varredura=varredura,
    )


CONSULTA_APROVACAO = (
    "MATCH (v:Verificacao) "
    "OPTIONAL MATCH (v)<-[r:FUNDAMENTA {carga: $carga}]-(d:Dispositivo) "
    "RETURN v.codigo AS codigo, v.nome AS nome, d.id AS dispositivo, d.referencia AS referencia, "
    "r.url AS url, r.justificativa AS justificativa, r.status AS status, r.curador AS curador "
    "ORDER BY codigo, dispositivo"
)


def plano_consulta(ambiente: str) -> dict[str, Any]:
    return {
        "ambiente": ambiente,
        "modo": "consulta",
        "consultas": [
            {"nome": "fundamenta", "cypher": CONSULTA_APROVACAO, "params": {"carga": CARGA}}
        ],
    }


def markdown_aprovacao(linhas: list[dict[str, Any]], ambiente: str, gerado_em: datetime) -> str:
    """Lista para o escritório marcar, vínculo por vínculo, gerada do que está no grafo."""
    partes = [
        f"# FUNDAMENTA proposto para aprovação ({ambiente})\n",
        f"Gerado do grafo em {gerado_em:%d/%m/%Y %H:%M} UTC. Curadoria do Garimpo, **sem validação "
        "do especialista**: todo vínculo está como `proposto` e aparece sinalizado nas respostas. "
        "Marque **Aprovar** ou **Rejeitar** em cada linha; o aprovado passa a `aprovado`, o "
        "rejeitado a `rejeitado` (sai das respostas).\n",
    ]
    por_codigo: dict[str, list[dict[str, Any]]] = {}
    for linha in linhas:
        por_codigo.setdefault(str(linha["codigo"]), []).append(linha)
    sem_vinculo = []
    for codigo, grupo in por_codigo.items():
        partes.append(f"## {codigo}: {grupo[0]['nome']}\n")
        vinculos = [g for g in grupo if g.get("dispositivo")]
        if not vinculos:
            sem_vinculo.append(codigo)
            partes.append("_Sem dispositivo público que a fundamente nas fontes coletadas._\n")
            continue
        for g in vinculos:
            partes.append(
                f"- [ ] Aprovar  [ ] Rejeitar: **{g['referencia']}** (`{g['dispositivo']}`, "
                f"status `{g['status']}`)\n  - Por quê: {g['justificativa']}\n  - Fonte: {g['url']}\n"
            )
    partes.append(
        f"\nTotal: {sum(1 for x in linhas if x.get('dispositivo'))} vínculos em "
        f"{len(por_codigo) - len(sem_vinculo)} verificações. Sem vínculo: "
        f"{', '.join(sem_vinculo) or 'nenhuma'}.\n"
    )
    return "\n".join(partes)
