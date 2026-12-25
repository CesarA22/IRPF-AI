"""Seed manual do núcleo da ontologia (Grafo 1) a partir de ``data/seed/ontologia/*.yaml``.

Tudo entra com ``origem=manual`` e ``status=aprovado``, nos nós E nas relações: as
ferramentas do agente só usam elementos aprovados, e relação sem status conta como
proposta (ADR 0001, combinado com o Sinapse no #13).

A ``pasta`` 5.x de cada TipoDocumento vem do material interno do escritório: fica num seed
PRIVADO opcional (``data/seed-privado/tipos_documento.yaml``, gitignored) e só entra no grafo.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from irpf_ai.pipelines.carga import Comando, No, Rel, comandos_merge, plano

DIR_PADRAO = Path("data/seed/ontologia")
PRIVADO_PADRAO = Path("data/seed-privado/tipos_documento.yaml")
# A pasta 5.x sai do manual interno do escritório (Treinamento DIRPF, slide 57): a Fonte do
# seed público que a pasta cita em ``pasta_fonte``.
FONTE_DA_PASTA = "cp:manual-interno"
CONTROLE = "normativo-seed"
# Dono explícito: só o que tem esta marca é gerido (e varrido) pelo seed. "origem manual" não
# basta: outra carga manual (ex.: legislação) pode criar Fonte com a mesma origem.
CARGA = "seed-nucleo"
# Sobe quando muda o que o plano grava (não só o YAML): a versão nova regrava tudo.
VERSAO_GERADOR = "4"
APROVADO = {"origem": "manual", "status": "aprovado", "carga": CARGA}
# Nos nós: estado atual. Um nó que voltou ao seed deixa de estar "retirado" (null remove).
NO_DO_SEED = {**APROVADO, "retirado_do_seed": None}
PROPOSTO = {**APROVADO, "status": "proposto", "proposta_do_seed": True}
# O CONFRONTA proposto nasce "proposto", e a decisão é do consultor: recarregar a mesma proposta
# preserva aprovado e rejeitado, como na curadoria do FUNDAMENTA. ``proposta_do_seed`` distingue
# a proposta já carregada do vínculo que o seed aprovava: quem muda de lista no YAML muda de
# status (promover é pôr em ``confronta``; voltar a propor, em ``confronta_propostos``).
_MERGE_PROPOSTAS = (
    "UNWIND $linhas AS l "
    "MATCH (a:Verificacao {codigo: l.de}) MATCH (b:TipoDocumento {codigo: l.para}) "
    "MERGE (a)-[r:CONFRONTA]->(b) "
    "SET r.status = CASE WHEN r.proposta_do_seed THEN r.status ELSE l.status END "
    "SET r += l.props, r.versao_carga = $versao_carga"
)


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Secao(_Modelo):
    numero: int = Field(ge=1, le=14)
    nome: str
    em_escopo: bool
    descricao: str


class TipoDocumento(_Modelo):
    codigo: str = Field(pattern=r"^TD-[A-Z0-9-]+$")
    nome: str
    descricao: str
    campos_essenciais: list[str]
    subsidia: list[int]


class TipoItem(_Modelo):
    codigo: str = Field(pattern=r"^TI-[A-Z0-9-]+$")
    nome: str
    natureza: Literal["ativo", "passivo"]
    descricao: str
    declarado_em: list[int]


class Verificacao(_Modelo):
    codigo: str = Field(pattern=r"^V\d{2}$")
    tipo: Literal["completude", "consistencia"]
    nome: str
    regra: str
    fontes_confrontadas: str
    nos_grafo2: list[str]
    confronta: list[str]
    # CONFRONTA que entra como proposto, para o consultor decidir: até lá a regra não cobra o
    # documento e o mostra como proposto (V15 e as demonstrações da controlada). A recarga
    # preserva a decisão; para o seed aprovar, o tipo passa para ``confronta``.
    confronta_propostos: list[str] = []
    codigos_receita: list[str] = []
    aplica_a_todos: bool = False
    ano_inicio: int | None = None
    limite_brl: float | None = None


class Fonte(_Modelo):
    id: str
    titulo: str
    tipo: str
    autoridade: int
    situacao: Literal["vigente", "minuta", "decisao_provisoria"]
    versao: str
    descricao: str
    url: str | None = None
    confidencial: bool = False


class Exigencia(_Modelo):
    tipo_documento: str
    grupo: str
    condicao: str | None = None


class Exige(_Modelo):
    tipo_item: str
    documentos: list[Exigencia]


class Seed(_Modelo):
    secoes: list[Secao]
    tipos_documento: list[TipoDocumento]
    tipos_item: list[TipoItem]
    verificacoes: list[Verificacao]
    fontes: list[Fonte]
    exige: list[Exige]

    @model_validator(mode="after")
    def _integridade(self) -> Seed:
        erros: list[str] = []
        if sorted(s.numero for s in self.secoes) != list(range(1, 15)):
            erros.append("as seções precisam ser exatamente 1..14")
        if sorted(v.codigo for v in self.verificacoes) != [f"V{n:02d}" for n in range(1, 16)]:
            erros.append("as verificações precisam ser exatamente V01..V15")
        tds = {t.codigo for t in self.tipos_documento}
        tis = {t.codigo for t in self.tipos_item}
        for nome, codigos in (("TipoDocumento", tds), ("TipoItem", tis)):
            if len(codigos) != len(
                self.tipos_documento if nome == "TipoDocumento" else self.tipos_item
            ):
                erros.append(f"{nome}: código repetido")
        for t in self.tipos_documento:
            erros += [f"{t.codigo}: seção {n} inexistente" for n in t.subsidia if not 1 <= n <= 14]
        for i in self.tipos_item:
            erros += [
                f"{i.codigo}: seção {n} inexistente" for n in i.declarado_em if not 1 <= n <= 14
            ]
        for v in self.verificacoes:
            erros += [
                f"{v.codigo}: confronta {c} inexistente"
                for c in (*v.confronta, *v.confronta_propostos)
                if c not in tds
            ]
            erros += [
                f"{v.codigo}: confronta {c} aprovado e proposto"
                for c in v.confronta_propostos
                if c in v.confronta
            ]
        for e in self.exige:
            if e.tipo_item not in tis:
                erros.append(f"EXIGE: tipo de item {e.tipo_item} inexistente")
            erros += [
                f"EXIGE {e.tipo_item}: {d.tipo_documento} inexistente"
                for d in e.documentos
                if d.tipo_documento not in tds
            ]
        if erros:
            raise ValueError("; ".join(erros))
        return self


def carregar_seed(diretorio: Path = DIR_PADRAO) -> Seed:
    dados: dict[str, Any] = {}
    for arquivo in sorted(diretorio.glob("*.yaml")):
        dados.update(yaml.safe_load(arquivo.read_text(encoding="utf-8")))
    return Seed.model_validate(dados)


def carregar_pastas(caminho: Path = PRIVADO_PADRAO) -> dict[str, str]:
    """``{codigo TD: pasta 5.x}`` do seed privado; vazio se o arquivo não existir."""
    if not caminho.is_file():
        return {}
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
    return {str(k): str(v) for k, v in (dados.get("pastas") or {}).items()}


def _props(modelo: BaseModel, sem: set[str]) -> dict[str, Any]:
    """Todos os campos geridos pelo seed, inclusive os vazios: ``None`` vai como null e o
    ``SET +=`` remove a propriedade (campo retirado do YAML não sobrevive). O que o seed não
    gere (ex.: ``embedding``) não aparece aqui e fica intacto."""
    return {k: v for k, v in modelo.model_dump().items() if k not in sem}


def grafo(seed: Seed, pastas: dict[str, str] | None = None) -> tuple[list[No], list[Rel]]:
    pastas = pastas or {}
    if pastas and FONTE_DA_PASTA not in {f.id for f in seed.fontes}:
        msg = f"seed sem a Fonte {FONTE_DA_PASTA}, que as pastas privadas citam"
        raise ValueError(msg)
    nos: list[No] = []
    rels: list[Rel] = []
    for s in seed.secoes:
        nos.append(No("SecaoDeclaracao", s.numero, {**_props(s, set()), **NO_DO_SEED}))
    for f in seed.fontes:
        nos.append(No("Fonte", f.id, {**_props(f, set()), **NO_DO_SEED}))
    for t in seed.tipos_documento:
        props = {**_props(t, {"subsidia"}), **NO_DO_SEED}
        if t.codigo in pastas:
            props["pasta"] = pastas[t.codigo]
            props["pasta_fonte"] = FONTE_DA_PASTA
        nos.append(No("TipoDocumento", t.codigo, props))
        rels += [
            Rel("SUBSIDIA", ("TipoDocumento", t.codigo), ("SecaoDeclaracao", n), APROVADO)
            for n in t.subsidia
        ]
    for i in seed.tipos_item:
        nos.append(No("TipoItem", i.codigo, {**_props(i, {"declarado_em"}), **NO_DO_SEED}))
        rels += [
            Rel("DECLARADO_EM", ("TipoItem", i.codigo), ("SecaoDeclaracao", n), APROVADO)
            for n in i.declarado_em
        ]
    for v in seed.verificacoes:
        sem = {"confronta", "confronta_propostos"}
        nos.append(No("Verificacao", v.codigo, {**_props(v, sem), **NO_DO_SEED}))
        rels += [
            Rel(
                "CONFRONTA",
                ("Verificacao", v.codigo),
                ("TipoDocumento", c),
                {**APROVADO, "proposta_do_seed": None},
            )
            for c in v.confronta
        ]
        rels += [
            Rel("CONFRONTA", ("Verificacao", v.codigo), ("TipoDocumento", c), PROPOSTO)
            for c in v.confronta_propostos
        ]
    for e in seed.exige:
        for d in e.documentos:
            # condicao null = exigência incondicional (a completude testa IS NULL). Vai sempre,
            # para a exigência que deixou de ser condicional perder a condição no grafo.
            props = {**APROVADO, "grupo": d.grupo, "condicao": d.condicao or None}
            rels.append(
                Rel("EXIGE", ("TipoItem", e.tipo_item), ("TipoDocumento", d.tipo_documento), props)
            )
    return nos, rels


def versao_carga(seed: Seed, pastas: dict[str, str]) -> str:
    conteudo = json.dumps(
        {"gerador": VERSAO_GERADOR, "seed": seed.model_dump(mode="json"), "pastas": pastas},
        sort_keys=True,
        ensure_ascii=False,
    )
    return "seed-" + hashlib.sha256(conteudo.encode()).hexdigest()[:12]


def varredura_seed() -> list[Comando]:
    """Só o que tem a marca deste seed e saiu dele.

    1. relações do seed não regravadas nesta versão;
    2. nós do seed fora da versão e SEM nenhuma relação restante (as do seed já saíram):
       DETACH DELETE;
    3. nós do seed fora da versão ainda ligados a outra carga (ex.: Dispositivo PERTENCE_A
       uma Fonte): ficam, perdem a marca e registram ``retirado_do_seed``.
    """
    return [
        Comando(
            "MATCH ()-[r]->() WHERE r.carga = $carga AND r.versao_carga <> $versao_carga DELETE r",
            {"carga": CARGA},
        ),
        Comando(
            "MATCH (n:Normativo {carga: $carga}) WHERE n.versao_carga <> $versao_carga "
            "AND NOT EXISTS { (n)--() } DELETE n",
            {"carga": CARGA},
        ),
        Comando(
            "MATCH (n:Normativo {carga: $carga}) WHERE n.versao_carga <> $versao_carga "
            "SET n.carga = null, n.retirado_do_seed = $versao_carga",
            {"carga": CARGA},
        ),
    ]


def plano_seed(seed: Seed, ambiente: str, pastas: dict[str, str] | None = None) -> dict[str, Any]:
    pastas = pastas or {}
    nos, rels = grafo(seed, pastas)
    propostas = [r for r in rels if r.props.get("proposta_do_seed")]
    comandos = comandos_merge(
        nos, [r for r in rels if r not in propostas], extras={}, substituir=False
    )
    if propostas:
        linhas = [
            {
                "de": r.de[1],
                "para": r.para[1],
                "status": r.props["status"],
                "props": {k: v for k, v in r.props.items() if k != "status"},
            }
            for r in propostas
        ]
        comandos.append(Comando(_MERGE_PROPOSTAS, {"linhas": linhas}))
    return plano(
        comandos,
        ambiente=ambiente,
        versao_carga=versao_carga(seed, pastas),
        controle=CONTROLE,
        varredura=varredura_seed(),
    )
