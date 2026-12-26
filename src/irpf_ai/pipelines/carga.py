"""Plano de carga no Neo4j: nós e relações viram comandos ``UNWIND`` + ``MERGE`` parametrizados.

O plano é JSON (comandos com Cypher fixo e parâmetros) para poder ser executado onde o banco
é alcançável: em development e staging o Neo4j só existe na rede interna do Railway, então
o plano vai pelo stdin para ``carga_remota`` rodando no container da ``api``.

- ``MERGE`` pela chave estável de cada label (ADR 0001, seção 2); valores sempre como
  parâmetro. Labels e tipos de relação vêm de listas fixas deste módulo, nunca de entrada.
- ``SET n = ...`` (o nó fica como o plano) ou ``SET n += ...`` (preserva o que outras etapas
  gravam), sempre com ``versao_carga``.
- Guardas abortam a transação antes de sobrescrever nó fora do escopo da carga; a varredura
  apaga só dentro do escopo (ex.: ``sintetico = true``). Rodar duas vezes não muda nada.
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
CAMPOS_DATA = ("data", "data_pagamento", "data_vencimento")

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
    "Trecho": ("Normativo", "id"),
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
        # modelo léxico dos trechos (nota técnica, figura 2)
        "FROM_DOCUMENT",
        "NEXT_CHUNK",
        "FROM_CHUNK",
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
    # Guarda: a consulta devolve `colisoes`; > 0 aborta a transação inteira (carga_remota).
    guarda: bool = False

    def json(self) -> dict[str, Any]:
        return {
            "cypher": self.cypher,
            "params": self.params,
            "datas": list(self.datas),
            "guarda": self.guarda,
        }


class PlanoInvalidoError(ValueError):
    pass


def _lotes(linhas: list[Any]) -> Iterable[list[Any]]:
    for i in range(0, len(linhas), LOTE):
        yield linhas[i : i + LOTE]


def _chave(label: str, chaves: Mapping[str, str] | None) -> str:
    """Propriedade usada no MERGE: a do ADR 0001 ou a sobreposta pela carga (ex.: sintético)."""
    return (chaves or {}).get(label, CHAVES[label][1])


Ponta = tuple[str, str | int]


def validar(
    nos: list[No],
    rels: list[Rel],
    chaves: Mapping[str, str] | None = None,
    externos: Iterable[Ponta] = (),
) -> None:
    """Labels e relações conhecidos, chaves únicas e toda relação com as duas pontas no plano
    (ou em ``externos``: nós de outra carga, que esta só referencia e nunca grava)."""
    vistos: set[Ponta] = set()
    for n in nos:
        if n.label not in CHAVES:
            raise PlanoInvalidoError(f"label desconhecido: {n.label}")
        if (n.label, n.chave) in vistos:
            raise PlanoInvalidoError(f"chave repetida: {n.label}:{n.chave}")
        if n.props.get(_chave(n.label, chaves)) != n.chave:
            raise PlanoInvalidoError(f"props sem a chave: {n.label}:{n.chave}")
        vistos.add((n.label, n.chave))
    conhecidos = vistos | set(externos)
    for r in rels:
        if r.tipo not in RELACOES:
            raise PlanoInvalidoError(f"relação desconhecida: {r.tipo}")
        for ponta in (r.de, r.para):
            if ponta not in conhecidos:
                raise PlanoInvalidoError(f"{r.tipo}: ponta ausente {ponta[0]}:{ponta[1]}")


def comandos_merge(
    nos: list[No],
    rels: list[Rel],
    *,
    extras: Mapping[str, Any],
    substituir: bool = True,
    chaves: Mapping[str, str] | None = None,
    externos: Iterable[Ponta] = (),
    dono: str | None = None,
    preservar_decisao: bool = False,
) -> list[Comando]:
    """``MERGE`` de nós (por label) e de relações (por tipo e labels das pontas).

    ``extras``: propriedades fixas gravadas em todo nó desta carga (ex.: ``sintetico``).
    ``substituir``: ``SET n = props`` (o nó fica exatamente como o plano); com ``False``,
    ``SET n += props``, que preserva o que outras etapas gravam no mesmo nó (ex.: o
    ``embedding`` de um TipoDocumento do seed).
    ``chaves``: propriedade de MERGE por label, quando a carga não usa a do ADR 0001.
    ``externos``: pontas de relação que pertencem a outra carga (ex.: ``SecaoDeclaracao`` do
    seed). Não são gravadas, para não tomar a ``versao_carga`` delas; use
    ``guardas_existencia`` para abortar se faltarem.
    ``dono``: marca ``carga`` desta carga (regravada depois do ``SET``, que com
    ``substituir`` a apagaria). Com ela, a relação é casada por (pontas, tipo,
    dono) e NÃO é criada se já houver a mesma relação de outra carga entre as mesmas pontas
    (ex.: um ``TRATA_DE`` curado): o vínculo alheio prevalece e nunca é sobrescrito.
    ``preservar_decisao``: o ``status`` é de quem decide no grafo. A carga guarda o que declarou
    em ``status_declarado`` e só muda o ``status`` quando passa a declarar outro.
    """
    externos = list(externos)
    validar(nos, rels, chaves, externos)
    atribuir = "=" if substituir else "+="
    comandos: list[Comando] = []

    def status(x: str) -> tuple[str, str]:
        """O que lê o status antes do ``SET`` da carga, e o que esse ``SET`` grava no fim. A primeira
        escrita pega a trava: a leitura espera a decisão que alguém esteja gravando."""
        if not preservar_decisao:
            return "", ""
        return (
            f"SET {x}.versao_carga = $versao_carga "
            f"WITH {x}, l, CASE WHEN {x}.status_declarado = l.props.status THEN {x}.status "
            "ELSE l.props.status END AS status ",
            f", {x}.status = status, {x}.status_declarado = l.props.status",
        )

    por_label: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n in nos:
        por_label[n.label].append({"chave": n.chave, "props": {**n.props, **extras}})
    antes, depois = status("n")
    for label, linhas in sorted(por_label.items()):
        grafo = CHAVES[label][0]
        cypher = (
            f"UNWIND $linhas AS l MERGE (n:{label} {{{_chave(label, chaves)}: l.chave}}) {antes}"
            f"SET n {atribuir} l.props, n:{grafo}, n.versao_carga = $versao_carga{depois}"
        )
        comandos += [Comando(cypher, {"linhas": lote}, CAMPOS_DATA) for lote in _lotes(linhas)]

    por_tipo: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rels:
        linha = {"de": r.de[1], "para": r.para[1], "props": dict(r.props)}
        por_tipo[(r.tipo, r.de[0], r.para[0])].append(linha)
    antes, depois = status("r")
    for (tipo, ld, lp), linhas in sorted(por_tipo.items()):
        pontas = (
            f"UNWIND $linhas AS l "
            f"MATCH (a:{ld} {{{_chave(ld, chaves)}: l.de}}) "
            f"MATCH (b:{lp} {{{_chave(lp, chaves)}: l.para}}) "
        )
        if dono is None:
            cypher = pontas + (
                f"MERGE (a)-[r:{tipo}]->(b) {antes}"
                f"SET r {atribuir} l.props, r.versao_carga = $versao_carga{depois}"
            )
            params: dict[str, Any] = {}
        else:
            cypher = pontas + (
                f"WHERE NOT EXISTS {{ (a)-[x:{tipo}]->(b) WHERE coalesce(x.carga, '') <> $dono }} "
                f"MERGE (a)-[r:{tipo} {{carga: $dono}}]->(b) {antes}"
                f"SET r {atribuir} l.props, r.carga = $dono, r.versao_carga = $versao_carga{depois}"
            )
            params = {"dono": dono}
        comandos += [Comando(cypher, {"linhas": lote, **params}) for lote in _lotes(linhas)]
    return comandos


def plano(
    comandos: list[Comando],
    *,
    ambiente: str,
    versao_carga: str,
    controle: str,
    varredura: list[Comando],
    antes: list[Comando] | None = None,
) -> dict[str, Any]:
    """Plano completo, numa transação: ``antes`` (guardas, limpeza), merges, ``varredura``
    e o nó ``:CargaControle`` da carga."""
    fechamento = Comando(
        "MERGE (c:CargaControle {id: $controle}) "
        "SET c.versao_carga = $versao_carga, c.concluida_em = datetime()",
        {"controle": controle},
    )
    todos = [*(antes or []), *comandos, *varredura, fechamento]
    for c in todos:
        c.params["versao_carga"] = versao_carga
    return {
        "ambiente": ambiente,
        "versao_carga": versao_carga,
        "controle": controle,
        "comandos": [c.json() for c in todos],
    }


# ------------------------------------------------------------- escopo sintético (#11)


def guardas_sinteticas(
    nos: list[No], *, chaves: Mapping[str, str], extras: Mapping[str, list[str]]
) -> list[Comando]:
    """Aborta se algum nó NÃO sintético já usa uma chave do plano (ou uma propriedade única
    listada em ``extras``, ex.: ``id_pseudonimo``): o MERGE o sobrescreveria."""
    valores: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for n in nos:
        valores[(n.label, _chave(n.label, chaves))].append(n.chave)
        for prop in extras.get(n.label, []):
            if n.props.get(prop) is not None:
                valores[(n.label, prop)].append(n.props[prop])
    comandos = []
    for (label, prop), lista in sorted(valores.items()):
        cypher = (
            f"UNWIND $valores AS v MATCH (n:{label} {{{prop}: v}}) "
            "WHERE coalesce(n.sintetico, false) = false RETURN count(n) AS colisoes"
        )
        comandos.append(Comando(cypher, {"valores": lista, "alvo": f"{label}.{prop}"}, guarda=True))
    return comandos


def guardas_dono(nos: list[No], dono: str) -> list[Comando]:
    """Aborta se algum nó do plano já existe com OUTRO dono (``carga`` diferente e não
    nula): o MERGE + SET o tomaria. Nó sem marca (retirado desta carga) pode ser retomado."""
    por_label: dict[str, list[Any]] = defaultdict(list)
    for n in nos:
        por_label[n.label].append(n.chave)
    return [
        Comando(
            f"UNWIND $valores AS v MATCH (n:{label} {{{CHAVES[label][1]}: v}}) "
            "WHERE n.carga IS NOT NULL AND n.carga <> $dono RETURN count(n) AS colisoes",
            {"valores": lista, "dono": dono, "alvo": f"{label} de outra carga"},
            guarda=True,
        )
        for label, lista in sorted(por_label.items())
    ]


def guardas_existencia(externos: Iterable[Ponta]) -> list[Comando]:
    """Aborta se alguma ponta externa (de outra carga) não existir: sem ela, o MATCH da
    relação não acharia nada e a relação sumiria em silêncio."""
    por_label: dict[str, list[Any]] = defaultdict(list)
    for label, chave in externos:
        por_label[label].append(chave)
    return [
        Comando(
            f"UNWIND $valores AS v OPTIONAL MATCH (n:{label} {{{CHAVES[label][1]}: v}}) "
            "WITH v, n WHERE n IS NULL RETURN count(v) AS colisoes",
            {"valores": sorted(set(lista), key=str), "alvo": f"{label} ausente (pré-requisito)"},
            guarda=True,
        )
        for label, lista in sorted(por_label.items())
    ]


def varredura_sintetica_por_chaves(nos: list[No], *, chaves: Mapping[str, str]) -> list[Comando]:
    """Antes dos merges: apaga o sintético cuja chave não está no plano (inclusive nós de
    versões anteriores gravados por outra chave, como o HMAC de uma chave já rotacionada).

    Nó sintético com marca ``carga``, ou retirado por outra carga (``retirado_de``, que fica
    por vínculo alheio), é de OUTRA carga (ex.: declaração sintética, #18) e fica: o
    sintético do #11 não tem marca."""
    por_label: dict[str, list[Any]] = defaultdict(list)
    for n in nos:
        por_label[n.label].append(n.chave)
    comandos = [
        Comando(
            "MATCH (n:Contribuinte {sintetico: true}) "
            "WHERE n.carga IS NULL AND n.retirado_de IS NULL "
            "AND NOT any(l IN labels(n) WHERE l IN $labels) DETACH DELETE n",
            {"labels": sorted(por_label)},
        )
    ]
    for label, lista in sorted(por_label.items()):
        prop = _chave(label, chaves)
        comandos.append(
            Comando(
                f"MATCH (n:{label}:Contribuinte {{sintetico: true}}) "
                "WHERE n.carga IS NULL AND n.retirado_de IS NULL "
                f"AND (n.{prop} IS NULL OR NOT n.{prop} IN $chaves) DETACH DELETE n",
                {"chaves": lista},
            )
        )
    return comandos


def varredura_sintetica() -> list[Comando]:
    """Depois dos merges: relações entre sintéticos que esta versão não regravou (as de
    outra carga, com marca ``carga``, ficam)."""
    return [
        Comando(
            "MATCH (:Contribuinte {sintetico: true})-[r]->(:Contribuinte {sintetico: true}) "
            "WHERE r.versao_carga <> $versao_carga AND r.carga IS NULL DELETE r",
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
