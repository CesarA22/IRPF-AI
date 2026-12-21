"""Plano de carga no Neo4j: nós e relações viram comandos ``UNWIND`` + ``MERGE`` parametrizados.

O plano é JSON (comandos com Cypher fixo e parâmetros) para poder ser executado onde o banco
é alcançável: em development e staging o Neo4j só existe na rede interna do Railway, então
o plano vai pelo stdin para ``carga_remota`` rodando no container da ``api``.

- ``MERGE`` pela chave estável de cada label (ADR 0001, seção 2); valores sempre como
  parâmetro. Labels e tipos de relação vêm de listas fixas deste módulo, nunca de entrada.
- Toda propriedade gravada é exatamente a do plano (``SET n = ...``) mais ``versao_carga``.
- A varredura apaga o que a carga anterior gravou e esta não regravou, só dentro do escopo
  da carga (ex.: ``sintetico = true``). Rodar duas vezes não muda nada.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from irpf_ai.pipelines import carga_remota

LOTE = 500
CAMPOS_DATA = ("data", "data_pagamento")

Grafo = Literal["Contribuinte", "Normativo"]

CHAVES: dict[str, tuple[Grafo, str]] = {
    "Dossie": ("Contribuinte", "id"),
    "PessoaFisica": ("Contribuinte", "id_pseudonimo"),
    "PessoaJuridica": ("Contribuinte", "cnpj"),
    "Documento": ("Contribuinte", "hash"),
    "ItemPatrimonial": ("Contribuinte", "id"),
    "Saldo": ("Contribuinte", "id"),
    "Movimento": ("Contribuinte", "id"),
    "FatoFiscal": ("Contribuinte", "id"),
    "SecaoDeclaracao": ("Normativo", "numero"),
    "TipoDocumento": ("Normativo", "codigo"),
    "TipoItem": ("Normativo", "codigo"),
    "Verificacao": ("Normativo", "codigo"),
    "Fonte": ("Normativo", "id"),
    "Dispositivo": ("Normativo", "id"),
    "Interpretacao": ("Normativo", "id"),
}

RELACOES = frozenset(
    {
        # Grafo 2 (nota técnica, tabela 11) + PARENTE_DE (combinado com o Sinapse, #19)
        "TITULAR_DE",
        "DEPENDENTE_EM",
        "POSSUI",
        "TEM_SALDO",
        "TEM_MOVIMENTO",
        "MANTIDO_EM",
        "PARTICIPACAO_EM",
        "CONTEM",
        "CONTRAPARTE",
        "BENEFICIARIO",
        "INTEGRA",
        "EMITIDO_POR",
        "EM_NOME_DE",
        "REFERE_SE_A",
        "EXTRAIDO_DE",
        "PARENTE_DE",
        # Grafo 1
        "EXIGE",
        "SUBSIDIA",
        "DECLARADO_EM",
        "CONFRONTA",
        "FUNDAMENTA",
        "TRATA_DE",
        "PERTENCE_A",
        "INTERPRETA",
        "ALTERA",
        "EXPLICA",
    }
)


@dataclass(frozen=True)
class No:
    label: str
    chave: str | int
    props: Mapping[str, Any]


@dataclass(frozen=True)
class Rel:
    tipo: str
    de: tuple[str, str | int]
    para: tuple[str, str | int]
    props: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Comando:
    cypher: str
    params: dict[str, Any]
    datas: tuple[str, ...] = ()

    def json(self) -> dict[str, Any]:
        return {"cypher": self.cypher, "params": self.params, "datas": list(self.datas)}


class PlanoInvalidoError(ValueError):
    pass


def _lotes(linhas: list[dict[str, Any]]) -> Iterable[list[dict[str, Any]]]:
    for i in range(0, len(linhas), LOTE):
        yield linhas[i : i + LOTE]


def validar(nos: list[No], rels: list[Rel]) -> None:
    """Labels e relações conhecidos, chaves únicas e toda relação com as duas pontas no plano."""
    vistos: set[tuple[str, str | int]] = set()
    for n in nos:
        if n.label not in CHAVES:
            raise PlanoInvalidoError(f"label desconhecido: {n.label}")
        if (n.label, n.chave) in vistos:
            raise PlanoInvalidoError(f"chave repetida: {n.label}:{n.chave}")
        if n.props.get(CHAVES[n.label][1]) != n.chave:
            raise PlanoInvalidoError(f"props sem a chave: {n.label}:{n.chave}")
        vistos.add((n.label, n.chave))
    for r in rels:
        if r.tipo not in RELACOES:
            raise PlanoInvalidoError(f"relação desconhecida: {r.tipo}")
        for ponta in (r.de, r.para):
            if ponta not in vistos:
                raise PlanoInvalidoError(f"{r.tipo}: ponta ausente {ponta[0]}:{ponta[1]}")


def comandos_merge(nos: list[No], rels: list[Rel], *, extras: Mapping[str, Any]) -> list[Comando]:
    """``MERGE`` de nós (por label) e de relações (por tipo e labels das pontas).

    ``extras``: propriedades fixas gravadas em todo nó desta carga (ex.: ``sintetico``).
    """
    validar(nos, rels)
    comandos: list[Comando] = []
    por_label: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n in nos:
        por_label[n.label].append({"chave": n.chave, "props": {**n.props, **extras}})
    for label, linhas in sorted(por_label.items()):
        grafo, chave = CHAVES[label]
        cypher = (
            f"UNWIND $linhas AS l MERGE (n:{label} {{{chave}: l.chave}}) "
            f"SET n = l.props, n:{grafo}, n.versao_carga = $versao_carga"
        )
        comandos += [Comando(cypher, {"linhas": lote}, CAMPOS_DATA) for lote in _lotes(linhas)]

    por_tipo: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rels:
        linha = {"de": r.de[1], "para": r.para[1], "props": dict(r.props)}
        por_tipo[(r.tipo, r.de[0], r.para[0])].append(linha)
    for (tipo, ld, lp), linhas in sorted(por_tipo.items()):
        cypher = (
            f"UNWIND $linhas AS l "
            f"MATCH (a:{ld} {{{CHAVES[ld][1]}: l.de}}) MATCH (b:{lp} {{{CHAVES[lp][1]}: l.para}}) "
            f"MERGE (a)-[r:{tipo}]->(b) SET r = l.props, r.versao_carga = $versao_carga"
        )
        comandos += [Comando(cypher, {"linhas": lote}) for lote in _lotes(linhas)]
    return comandos


def plano(
    comandos: list[Comando],
    *,
    ambiente: str,
    versao_carga: str,
    controle: str,
    varredura: list[Comando],
) -> dict[str, Any]:
    """Plano completo: merges, varredura do escopo e o nó ``:CargaControle`` da carga."""
    fechamento = Comando(
        "MERGE (c:CargaControle {id: $controle}) "
        "SET c.versao_carga = $versao_carga, c.concluida_em = datetime()",
        {"controle": controle},
    )
    todos = [*comandos, *varredura, fechamento]
    for c in todos:
        c.params["versao_carga"] = versao_carga
    return {
        "ambiente": ambiente,
        "versao_carga": versao_carga,
        "controle": controle,
        "comandos": [c.json() for c in todos],
    }


def varredura_sintetica() -> list[Comando]:
    """Apaga só o sintético que esta versão não regravou (relações primeiro, depois nós)."""
    return [
        Comando(
            "MATCH (:Contribuinte {sintetico: true})-[r]->(:Contribuinte {sintetico: true}) "
            "WHERE r.versao_carga <> $versao_carga DELETE r",
            {},
        ),
        Comando(
            "MATCH (n:Contribuinte {sintetico: true}) WHERE n.versao_carga <> $versao_carga "
            "DETACH DELETE n",
            {},
        ),
    ]


def executar_no_railway(plano_carga: dict[str, Any], ambiente: str) -> dict[str, Any]:
    """Executa o plano no Neo4j do ``ambiente``, de dentro do container da ``api``.

    O executor (``carga_remota``, autocontido) vai como código no ``python -c`` e o plano vai
    pelo stdin: nada de segredo ou dado na linha de comando. Production é recusado aqui e
    de novo no executor.
    """
    if ambiente not in ("development", "staging"):
        raise PlanoInvalidoError(f"carga direta só em development/staging, não em {ambiente}")
    railway = shutil.which("railway")
    if railway is None:
        raise PlanoInvalidoError("CLI do railway não encontrada no PATH")
    fonte = base64.b64encode(Path(carga_remota.__file__).read_bytes()).decode("ascii")
    bootstrap = f"import base64;exec(compile(base64.b64decode('{fonte}'),'carga_remota','exec'))"
    r = subprocess.run(  # noqa: S603  (argumentos fixos; o plano vai pelo stdin)
        [railway, "ssh", "-e", ambiente, "-s", "api", "--", "python", "-c", bootstrap],
        input=json.dumps(plano_carga, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=600,
        check=False,
    )
    linhas = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
    if r.returncode != 0 or not linhas:
        raise PlanoInvalidoError(f"carga falhou ({r.returncode}): {r.stderr.strip()[-500:]}")
    resultado: dict[str, Any] = json.loads(linhas[-1])
    return resultado
