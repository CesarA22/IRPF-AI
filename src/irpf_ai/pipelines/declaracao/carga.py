"""Declaração do exercício ANTERIOR (lida pelo parser do #18) → Grafo 2. Determinístico, sem LLM.

Modelo (decisão do Maestro, ADR 0003 seção 4 e ADR 0006): a declaração NÃO cria ``Dossie``.

- Ela é um ``Documento`` ``TD-DECLARACAO-ANTERIOR`` que ``INTEGRA`` o dossiê em análise do
  mesmo titular (ano-calendário seguinte), fica ``EM_NOME_DE`` dele e ``REFERE_SE_A`` cada item
  que declara.
- Por item, ``Saldo`` de 31/12 do ano da declaração (``fonte_dado=declaracao``,
  ``base=custo``) com ``EXTRAIDO_DE`` (página, confiança 1,0). O item é o da pessoa casado por
  ``identificador``; sem par, vira ``ItemPatrimonial`` novo da pessoa.
- Só ``status == "ok"`` carrega: ``revisao`` e ``sem_texto`` levantam ``NaoCarregavelError``.
  Também aborta se sobrar CPF ou o nome do titular em texto que iria para o grafo.
- Pessoa pelo HMAC do CPF; no modo sintético, pelo id estável do #11 (CPF fora da
  especificação aborta: dado real nunca entra como sintético). Nome de pessoa nunca entra.
- Dono explícito ``carga = declaracao``, com ``escopo_carga = <dossiê>`` em todo nó desta
  carga: guardas antes, varredura só nesse escopo depois.
- O mesmo PDF já recebido pela ingestão (#5: ``recebido_via = 'ingestao'``, sem ``carga``,
  ligado ao mesmo dossiê) é aceito: o nó continua da ingestão, ganha só ``tipo_extraido`` e
  ``escopo_carga``, e recebe os vínculos desta carga. ``tipo_codigo`` fica para o
  Classificador (#92, ADR 0008). Documento ligado a outro dossiê aborta. O ``Documento`` desta
  carga é gravado com ``SET +=``: o que a ingestão pôs nele depois (id, mime, recebido_em)
  fica.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict

from irpf_ai.core.security import normalizar_cpf, resta_cpf_em_claro
from irpf_ai.pipelines.carga import CHAVES, Comando, No, Rel, comandos_merge, plano
from irpf_ai.pipelines.declaracao.parser import DeclaracaoExtraida
from irpf_ai.pipelines.sinteticos import PREFIXO, Spec, cpf_sintetico

DONO = "declaracao"
VERSAO_MAPEAMENTO = "1"
MAPEAMENTO_PADRAO = Path("data/seed/declaracao/mapeamento.yaml")
TIPO_DOCUMENTO = "TD-DECLARACAO-ANTERIOR"
RECEBIDO_VIA_INGESTAO = "ingestao"  # o nó :Documento que a ingestão (#5) grava
CHAVES_SINTETICAS = {"PessoaFisica": "id_sintetico"}
# ADR 0003: status de Dossie em aberto|em_analise|concluido|arquivado. A declaração anterior
# só entra em dossiê ainda em análise.
STATUS_EM_ANALISE = ("aberto", "em_analise")
# TODO(#87): transição. Dossie sem status conta como em_analise até toda carga gravar status.
STATUS_TRANSICAO = "em_analise"
# Propriedades geradas pelo código (ids, hashes, pseudônimos): fora da varredura de PII.
_GERADAS = frozenset({"id", "hash", "id_pseudonimo", "id_sintetico", "cnpj", "tipo_codigo"})


class NaoCarregavelError(ValueError):
    """A declaração não pode ir para o grafo. A mensagem nunca traz CPF, nome ou valor."""


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RegraBem(_Modelo):
    grupo: str
    codigo: str | None = None
    exterior: bool | None = None
    tipo: str | None


class Pais(_Modelo):
    iso2: str
    nomes: list[str]


class Mapeamento(_Modelo):
    versao: int
    bens: list[RegraBem]
    dividas: str
    paises: dict[str, Pais]


def carregar_mapeamento(caminho: Path = MAPEAMENTO_PADRAO) -> Mapeamento:
    return Mapeamento.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")))


def ids_sinteticos(spec: Spec) -> dict[str, str]:
    """CPF sintético (11 dígitos) → id estável do #11. Só em memória."""
    return {cpf_sintetico(c): f"{PREFIXO}PF-{c}" for c in spec.pessoas}


def _sem_acento(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in base if not unicodedata.combining(c)).upper()


def _palavras(texto: str) -> str:
    return " ".join(re.findall(r"[A-Z0-9]+", _sem_acento(texto)))


def pais_iso(m: Mapeamento, codigo: str | None, nome: str | None) -> str:
    """Código e nome impressos precisam concordar com a tabela; senão aborta (sem chute)."""
    if codigo is None or nome is None:
        raise NaoCarregavelError("bem sem país")
    pais = m.paises.get(codigo)
    if pais is None:
        raise NaoCarregavelError(f"país {codigo} sem mapeamento em {MAPEAMENTO_PADRAO.name}")
    if _palavras(nome) not in {_palavras(n) for n in pais.nomes}:
        raise NaoCarregavelError(f"país {codigo}: nome impresso não confere com a tabela")
    return pais.iso2


def tipo_item(m: Mapeamento, grupo: str, codigo: str, exterior: bool) -> str | None:
    """Regra mais específica: país (exterior) pesa mais que código, que pesa mais que grupo."""
    candidatas = [
        r
        for r in m.bens
        if r.grupo == grupo and r.codigo in (None, codigo) and r.exterior in (None, exterior)
    ]
    if not candidatas:
        return None
    regra = max(candidatas, key=lambda r: 2 * (r.exterior is not None) + (r.codigo is not None))
    return regra.tipo


# ----------------------------------------------------------------------- PII


# CPF: só o detector central (core.security.resta_cpf_em_claro), o mesmo do Extrator e do chat.


def _textos(nos: Iterable[No], rels: Iterable[Rel]) -> Iterable[str]:
    for props in [*(n.props for n in nos), *(r.props for r in rels)]:
        for k, v in props.items():
            if isinstance(v, str) and k not in _GERADAS:
                yield v


def _palavras_do_nome(nome: str) -> list[str]:
    """Palavras com pelo menos duas letras: máscara (``***``), iniciais soltas e números não
    servem para provar que o nome não sobrou."""
    return [t for t in _palavras(nome).split() if sum(c.isalpha() for c in t) >= 2]


def verificar_pii(nos: Iterable[No], rels: Iterable[Rel], nome: str) -> None:
    """Nenhum CPF (formato canônico, ou qualquer variante com DV válido) e nem o nome do
    titular (completo ou primeiro + último) em texto que iria para o grafo. Nome sem palavras
    utilizáveis (ex.: coberto por asteriscos) recusa: não há como provar a ausência."""
    tokens = _palavras_do_nome(nome)
    if not tokens:
        raise NaoCarregavelError(
            "nome do titular sem palavras utilizáveis: não há como provar que não sobrou em claro"
        )
    # Nome integral também: inicial intermediária e partícula antes de apóstrofo ficam nele.
    alvos = {" ".join(tokens), f"{tokens[0]} {tokens[-1]}", _palavras(nome)}
    padroes = [re.compile(rf"(?<![A-Z0-9]){re.escape(a)}(?![A-Z0-9])") for a in alvos]
    for texto in _textos(nos, rels):
        if resta_cpf_em_claro(texto):
            raise NaoCarregavelError("CPF em claro em texto que iria para o grafo")
        if any(p.search(_palavras(texto)) for p in padroes):
            raise NaoCarregavelError("nome do titular em claro em texto que iria para o grafo")


# ------------------------------------------------------------------- mapeamento


@dataclass(frozen=True)
class ItemExistente:
    id: str
    natureza: str


@dataclass(frozen=True)
class DossieAlvo:
    """Dossiê em análise do titular, lido do grafo antes do plano (``consulta_alvo``)."""

    id: str
    ano_calendario: int
    status: str | None
    # identificador normalizado (``chave_identificador``) → itens da titular e dependentes
    itens: Mapping[str, list[ItemExistente]]


@dataclass(frozen=True)
class Mapeado:
    dossie: str
    documento: str
    versao_carga: str
    sintetico: bool
    titular: tuple[str, str]
    nos: list[No]  # Documento e itens novos (desta carga)
    saldos: list[No]  # desta carga, ou de outra com o mesmo valor (só ganha EXTRAIDO_DE)
    externos: list[tuple[str, str]]  # dossiê, titular e itens casados: nunca gravados
    rels: list[Rel]
    itens_casados: int
    itens_novos: int
    itens_sem_tipo: int


def chave_identificador(texto: str) -> str:
    """Casamento de item por identificador: só letras e dígitos, sem acento, maiúsculas."""
    return _palavras(texto)


def _valor(v: Decimal) -> float:
    return float(v)


def _resumo(texto: str) -> str:
    return hashlib.sha256(_palavras(texto).encode()).hexdigest()[:10]


def chave_titular(
    cpf: str, pseudonimizar: Callable[[str], str], sinteticos: Mapping[str, str] | None
) -> tuple[str, str]:
    """(propriedade, valor) da PessoaFisica no grafo. Nunca o CPF."""
    digitos = normalizar_cpf(cpf)
    if sinteticos is None:
        return ("id_pseudonimo", pseudonimizar(digitos))
    sid = sinteticos.get(digitos)
    if sid is None:
        raise NaoCarregavelError(
            "modo sintético: CPF fora da especificação do #11 (pode ser dado real)"
        )
    return ("id_sintetico", sid)


class _Mapeador:
    def __init__(
        self, d: DeclaracaoExtraida, pdf_hash: str, m: Mapeamento, alvo: DossieAlvo,
        titular: tuple[str, str], sintetico: bool,
    ) -> None:  # fmt: skip
        self.d, self.m, self.doc, self.alvo = d, m, pdf_hash, alvo
        self.titular = titular
        self.marca: dict[str, Any] = {"escopo_carga": alvo.id}
        if sintetico:
            self.marca["sintetico"] = True
        self.nos: list[No] = []
        self.saldos: list[No] = []
        self.externos: list[tuple[str, str]] = [("Dossie", alvo.id), titular]
        self.rels: list[Rel] = []
        self.vistos: Counter[str] = Counter()
        self.casados = self.novos = self.sem_tipo = 0

    def unico(self, base: str) -> str:
        """Chave por conteúdo, não por ordem: retirar um item não renumera os outros."""
        self.vistos[base] += 1
        return base if self.vistos[base] == 1 else f"{base}-{self.vistos[base]}"

    def item(
        self, identificador: str, natureza: str, base_id: str, props: dict[str, Any]
    ) -> tuple[str, str]:
        candidatos = self.alvo.itens.get(chave_identificador(identificador), [])
        if len(candidatos) > 1:
            raise NaoCarregavelError("identificador ambíguo entre os itens da pessoa")
        if candidatos:
            existente = candidatos[0]
            if existente.natureza != natureza:
                raise NaoCarregavelError("item casado por identificador com natureza diferente")
            ref = ("ItemPatrimonial", existente.id)
            if ref in self.externos:
                raise NaoCarregavelError("dois itens da declaração casam com o mesmo item")
            self.externos.append(ref)
            self.casados += 1
            return ref
        iid = self.unico(base_id)
        todas = {"id": iid, "natureza": natureza, "identificador": identificador, **props}
        self.nos.append(No("ItemPatrimonial", iid, {k: v for k, v in todas.items()
                                                       if v is not None} | self.marca))  # fmt: skip
        self.rels.append(Rel("POSSUI", self.titular, ("ItemPatrimonial", iid),
                             {"percentual": 100.0}))  # fmt: skip
        self.novos += 1
        return ("ItemPatrimonial", iid)

    def saldo(self, item: tuple[str, str], valor: Decimal, pagina: int) -> None:
        data = f"{self.d.ano_calendario}-12-31"
        sid = f"{item[1]}/saldo/{data}/declaracao"
        props = {"id": sid, "data": data, "valor": _valor(valor), "moeda": "BRL",
                 "base": "custo", "fonte_dado": "declaracao", **self.marca}  # fmt: skip
        self.saldos.append(No("Saldo", sid, props))
        ref = ("Saldo", sid)
        doc = ("Documento", self.doc)
        self.rels += [
            Rel("TEM_SALDO", item, ref),
            Rel("EXTRAIDO_DE", ref, doc, {"pagina": pagina, "confianca": 1.0}),
            Rel("REFERE_SE_A", doc, item),
        ]

    def mapear(self) -> None:
        d, did = self.d, self.alvo.id
        doc_props = {"hash": self.doc, "tipo_codigo": TIPO_DOCUMENTO,
                     "ano_calendario": d.ano_calendario, "exercicio": d.exercicio,
                     "descricao": f"Declaração de Ajuste Anual do exercício {d.exercicio}",
                     **self.marca}  # fmt: skip
        self.nos.append(No("Documento", self.doc, doc_props))
        doc = ("Documento", self.doc)
        self.rels += [Rel("INTEGRA", doc, ("Dossie", did)), Rel("EM_NOME_DE", doc, self.titular)]
        base = f"{did}/declaracao-anterior"
        for b in d.bens:
            iso = pais_iso(self.m, b.pais_codigo, b.pais_nome)
            tipo = tipo_item(self.m, b.grupo, b.codigo, exterior=iso != "BR")
            ref = self.item(b.discriminacao, "ativo",
                            f"{base}/bem/{b.grupo}{b.codigo}-{_resumo(b.discriminacao)}",
                            {"tipo_codigo": tipo, "pais": iso, "grupo_receita": b.grupo,
                             "codigo_receita": b.codigo})  # fmt: skip
            self.sem_tipo += tipo is None and ref[1].startswith(base)
            self.saldo(ref, b.saldo_atual, b.pagina)
        for dv in d.dividas:
            ref = self.item(dv.discriminacao, "passivo",
                            f"{base}/divida/{dv.codigo}-{_resumo(dv.discriminacao)}",
                            {"tipo_codigo": self.m.dividas, "codigo_receita": dv.codigo})  # fmt: skip
            self.saldo(ref, dv.saldo_atual, dv.pagina)


def _versao(m: _Mapeador, sintetico: bool) -> str:
    conteudo: list[list[Any]] = [[n.label, n.chave, dict(n.props)] for n in [*m.nos, *m.saldos]]
    conteudo += [[r.tipo, r.de, r.para, dict(r.props)] for r in m.rels]
    bruto = json.dumps([VERSAO_MAPEAMENTO, sintetico, conteudo], sort_keys=True, default=str)
    return "decl-" + hashlib.sha256(bruto.encode()).hexdigest()[:12]


def mapear(
    d: DeclaracaoExtraida,
    pdf_hash: str,
    *,
    mapeamento: Mapeamento,
    alvo: DossieAlvo,
    titular: tuple[str, str],
    sintetico: bool,
) -> Mapeado:
    """Declaração ``ok`` → nós e relações no dossiê em análise. Aborta antes de qualquer escrita
    se algo falhar. ``titular`` é a chave da pessoa no grafo (``chave_titular``)."""
    if d.status != "ok":
        raise NaoCarregavelError(f"status {d.status}: só declaração 'ok' carrega")
    if d.exercicio is None or d.ano_calendario is None or d.cpf is None:
        raise NaoCarregavelError("identificação incompleta (exercício, ano-calendário ou CPF)")
    if not d.nome:
        raise NaoCarregavelError(
            "nome do titular não lido: sem ele não há como provar que não sobrou em claro"
        )
    if alvo.ano_calendario != d.ano_calendario + 1:
        raise NaoCarregavelError("o dossiê em análise não é do ano-calendário seguinte")
    if (alvo.status or STATUS_TRANSICAO) not in STATUS_EM_ANALISE:  # TODO(#87)
        raise NaoCarregavelError(f"dossiê com status {alvo.status!r}: só {STATUS_EM_ANALISE}")
    ref_titular = ("PessoaFisica", titular[1])
    mp = _Mapeador(d, pdf_hash, mapeamento, alvo, ref_titular, sintetico)
    mp.mapear()
    verificar_pii([*mp.nos, *mp.saldos], mp.rels, d.nome)
    return Mapeado(
        dossie=alvo.id,
        documento=pdf_hash,
        versao_carga=_versao(mp, sintetico),
        sintetico=sintetico,
        titular=ref_titular,
        nos=mp.nos,
        saldos=mp.saldos,
        externos=mp.externos,
        rels=mp.rels,
        itens_casados=mp.casados,
        itens_novos=mp.novos,
        itens_sem_tipo=mp.sem_tipo,
    )


# ------------------------------------------------------------- dossiê em análise


def consulta_alvo(titular: tuple[str, str], ano_calendario: int, sintetico: bool) -> dict[str, Any]:
    """Plano de leitura: dossiês do titular no ano-calendário e os itens da titular e dos
    dependentes (menos os desta carga, que ela recria). Pessoa, dossiê e itens só do mesmo
    escopo (real ou sintético): a pessoa sintética do #11 também tem ``id_pseudonimo``."""
    prop = titular[0] if titular[0] in ("id_pseudonimo", "id_sintetico") else "id_pseudonimo"
    cypher = (
        f"MATCH (p:PessoaFisica {{{prop}: $pessoa}})-[:TITULAR_DE]->(d:Dossie) "
        "WHERE d.ano_calendario = $ac AND coalesce(p.sintetico, false) = $sintetico "
        "AND coalesce(d.sintetico, false) = $sintetico "
        "OPTIONAL MATCH (q:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(d) "
        "WHERE coalesce(q.sintetico, false) = $sintetico "
        "OPTIONAL MATCH (q)-[:POSSUI]->(i:ItemPatrimonial) "
        "WHERE coalesce(i.carga, i.retirado_de, '') <> $dono "
        "AND coalesce(i.sintetico, false) = $sintetico "
        "WITH d, collect(DISTINCT CASE WHEN i IS NULL THEN null ELSE "
        "{id: i.id, natureza: i.natureza, identificador: i.identificador} END) AS itens "
        "RETURN d.id AS dossie, d.ano_calendario AS ano_calendario, d.status AS status, "
        "itens ORDER BY dossie"
    )
    return {
        "modo": "consulta",
        "consultas": [{"nome": "alvo", "cypher": cypher,
                       "params": {"pessoa": titular[1], "ac": ano_calendario, "dono": DONO,
                                  "sintetico": sintetico}}],
    }  # fmt: skip


def alvo_da_consulta(linhas: list[dict[str, Any]]) -> DossieAlvo:
    if not linhas:
        raise NaoCarregavelError("nenhum dossiê em análise do titular no ano-calendário seguinte")
    if len(linhas) > 1:
        raise NaoCarregavelError("mais de um dossiê do titular no ano-calendário seguinte")
    itens: dict[str, list[ItemExistente]] = defaultdict(list)
    for i in linhas[0]["itens"]:
        if i and i.get("identificador"):
            itens[chave_identificador(i["identificador"])].append(
                ItemExistente(i["id"], i.get("natureza") or "")
            )
    linha = linhas[0]
    return DossieAlvo(
        linha["dossie"], int(linha["ano_calendario"]), linha.get("status"), dict(itens)
    )


# ------------------------------------------------------------------------ plano


def _prop(label: str, sintetico: bool) -> str:
    return (CHAVES_SINTETICAS if sintetico else {}).get(label, CHAVES[label][1])


def _guarda(cypher: str, params: dict[str, Any], alvo: str) -> Comando:
    return Comando(cypher, {**params, "alvo": alvo}, guarda=True)


def _guardas(m: Mapeado) -> list[Comando]:
    """Antes de escrever, aborta se:
    - o titular não é TITULAR_DE do dossiê em análise, ou algum item casado sumiu, ou
      pessoa, dossiê, item ou saldo reutilizado é do outro escopo (real ou sintético);
    - um nó desta carga já existe com outra origem (marca alheia, ou sem marca e nunca
      retirado por esta), ou do outro escopo (real ou sintético);
    - um saldo de outra carga com a mesma chave difere em data, valor, base ou fonte."""
    pessoa = _prop("PessoaFisica", m.sintetico)
    comandos = [
        # Ligado a outro dossiê por vínculo alheio, ou recebido pela ingestão (aí qualquer
        # vínculo conta, mesmo o INTEGRA que esta carga criou e a ingestão reaproveitou).
        _guarda(
            "OPTIONAL MATCH (n:Documento {hash: $documento})-[r:INTEGRA]->(d:Dossie) "
            "WHERE d.id <> $dossie AND (coalesce(r.carga, '') <> $dono "
            "OR coalesce(n.recebido_via, '') = $ingestao) RETURN count(d) AS colisoes",
            {
                "documento": m.documento,
                "dossie": m.dossie,
                "dono": DONO,
                "ingestao": RECEBIDO_VIA_INGESTAO,
            },
            "Documento ligado a outro dossiê",
        ),
        _guarda(
            "OPTIONAL MATCH (n:Documento {hash: $documento}) "
            "WHERE coalesce(n.recebido_via, '') = $ingestao "
            "AND NOT EXISTS { (n)-[:INTEGRA]->(:Dossie {id: $dossie}) } "
            "RETURN count(n) AS colisoes",
            {"documento": m.documento, "dossie": m.dossie, "ingestao": RECEBIDO_VIA_INGESTAO},
            "Documento da ingestão fora do dossiê",
        ),
        _guarda(
            f"OPTIONAL MATCH (p:PessoaFisica {{{pessoa}: $pessoa}})-[:TITULAR_DE]->"
            "(d:Dossie {id: $dossie}) WHERE coalesce(d.status, $transicao) IN $status "
            "AND coalesce(p.sintetico, false) = $sintetico "
            "AND coalesce(d.sintetico, false) = $sintetico "
            "WITH count(d) AS n RETURN CASE WHEN n = 1 THEN 0 ELSE 1 END AS colisoes",
            {
                "pessoa": m.titular[1],
                "dossie": m.dossie,
                "status": list(STATUS_EM_ANALISE),
                "transicao": STATUS_TRANSICAO,
                "sintetico": m.sintetico,
            },  # TODO(#87): sem coalesce quando a #87 fechar
            "titular e dossiê em análise",
        ),
    ]
    casados = [k for label, k in m.externos if label == "ItemPatrimonial"]
    if casados:
        comandos.append(_guarda(
            "UNWIND $valores AS v OPTIONAL MATCH (n:ItemPatrimonial {id: v}) "
            "WITH v, n WHERE n IS NULL OR coalesce(n.sintetico, false) <> $sintetico "
            "RETURN count(v) AS colisoes",
            {"valores": casados, "sintetico": m.sintetico},
            "item casado ausente ou do outro escopo",
        ))  # fmt: skip
    comandos.append(_guarda(
        "UNWIND $valores AS v MATCH (n:Documento {hash: v}) "
        "WHERE NOT ((coalesce(n.carga, n.retirado_de, '') = $dono "
        "AND coalesce(n.sintetico, false) = $sintetico) OR (n.carga IS NULL "
        "AND n.retirado_de IS NULL AND coalesce(n.recebido_via, '') = $ingestao)) "
        "RETURN count(n) AS colisoes",
        {"valores": [m.documento], "dono": DONO, "sintetico": m.sintetico,
         "ingestao": RECEBIDO_VIA_INGESTAO},
        "Documento de outra origem",
    ))  # fmt: skip
    proprios: dict[str, list[Any]] = defaultdict(list)
    for n in m.nos:
        if n.label != "Documento":  # conferido acima: pode ser o da ingestão
            proprios[n.label].append(n.chave)
    for label, valores in sorted(proprios.items()):
        comandos.append(_guarda(
            f"UNWIND $valores AS v MATCH (n:{label} {{{CHAVES[label][1]}: v}}) "
            "WHERE coalesce(n.carga, n.retirado_de, '') <> $dono "
            "OR coalesce(n.sintetico, false) <> $sintetico RETURN count(n) AS colisoes",
            {"valores": valores, "dono": DONO, "sintetico": m.sintetico},
            f"{label} de outra origem",
        ))  # fmt: skip
    comandos.append(_guarda(
        "UNWIND $linhas AS l MATCH (n:Saldo {id: l.id}) "
        "WHERE coalesce(n.sintetico, false) <> $sintetico "
        "OR (coalesce(n.carga, n.retirado_de, '') <> $dono AND (n.data <> date(l.data) "
        "OR n.valor <> l.valor OR coalesce(n.base, '') <> l.base "
        "OR coalesce(n.fonte_dado, '') <> l.fonte_dado)) RETURN count(n) AS colisoes",
        {"linhas": [dict(s.props) for s in m.saldos], "dono": DONO, "sintetico": m.sintetico},
        "Saldo de outra carga com outro valor",
    ))  # fmt: skip
    return comandos


def _comando_saldos(m: Mapeado) -> Comando:
    """Saldo que não existe é criado com a marca; o desta carga (ou retirado por ela) é
    regravado; o de outra carga, já conferido pela guarda, fica como está."""
    return Comando(
        "UNWIND $linhas AS l MERGE (n:Saldo {id: l.chave}) "
        "ON CREATE SET n.carga = $dono "
        "WITH n, l WHERE n.carga = $dono OR (n.carga IS NULL AND n.retirado_de = $dono) "
        "SET n = l.props, n:Contribuinte, n.carga = $dono, n.versao_carga = $versao_carga",
        {"linhas": [{"chave": s.chave, "props": dict(s.props)} for s in m.saldos],
         "dono": DONO},
        datas=("data",),
    )  # fmt: skip


def _comandos_documento(m: Mapeado) -> list[Comando]:
    """Antes de tudo, o ``INTEGRA`` desta carga num documento já recebido pela ingestão neste
    dossiê (o atual ou o de um PDF anterior) passa a ser da ingestão: sem a marca, a varredura
    de uma troca de PDF tira só os vínculos desta carga e o nó fica no dossiê.

    O ``Documento`` desta carga (criado com a marca, ou dela, ou retirado por ela) recebe as
    propriedades com ``SET +=`` e ``tipo_extraido`` (com ``tipo_extraido_por``, para o Extrator,
    #91/ADR 0009, não apagar a leitura desta carga); ``tipo_codigo`` só se ele não veio também
    pela ingestão (aí o tipo é do Classificador, que pode tê-lo corrigido). O da ingestão
    (sem dono) só ganha ``tipo_extraido`` e ``escopo_carga``. As guardas recusaram o resto."""
    props = {k: v for k, v in next(n.props for n in m.nos if n.label == "Documento").items()
             if k != "tipo_codigo"}  # fmt: skip
    return [
        Comando(
            "MATCH (n:Documento {escopo_carga: $dossie})-[r:INTEGRA {carga: $dono}]->"
            "(:Dossie {id: $dossie}) WHERE n.recebido_via = $ingestao "
            "REMOVE r.carga, r.versao_carga",
            {"dossie": m.dossie, "dono": DONO, "ingestao": RECEBIDO_VIA_INGESTAO},
        ),
        Comando(
            "MERGE (n:Documento {hash: $documento}) ON CREATE SET n.carga = $dono "
            "WITH n WHERE n.carga = $dono OR (n.carga IS NULL AND n.retirado_de = $dono) "
            "SET n += $props, n:Contribuinte, n.carga = $dono, n.versao_carga = $versao_carga, "
            "n.tipo_extraido = $tipo, n.tipo_extraido_por = $dono, n.tipo_codigo = CASE "
            "WHEN coalesce(n.recebido_via, '') = $ingestao THEN n.tipo_codigo ELSE $tipo END "
            "REMOVE n.retirado_de, n.retirado_da_carga",
            {"documento": m.documento, "dono": DONO, "props": props, "tipo": TIPO_DOCUMENTO,
             "ingestao": RECEBIDO_VIA_INGESTAO},
        ),
        Comando(
            "MATCH (n:Documento {hash: $documento}) WHERE n.carga IS NULL "
            "AND n.retirado_de IS NULL AND n.recebido_via = $ingestao "
            "SET n.tipo_extraido = $tipo, n.tipo_extraido_por = $dono, n.escopo_carga = $dossie",
            {"documento": m.documento, "ingestao": RECEBIDO_VIA_INGESTAO,
             "tipo": TIPO_DOCUMENTO, "dossie": m.dossie, "dono": DONO},
        ),
    ]  # fmt: skip


def _varredura(m: Mapeado) -> list[Comando]:
    """Só no escopo desta carga neste dossiê (``escopo_carga``) e só o que é dela. Nó que saiu
    perde as relações desta carga; se sobrar vínculo de outra carga, fica sem a marca
    (``retirado_de``), senão é apagado. Depois, relações desta carga não regravadas."""
    escopo = {"dono": DONO, "dossie": m.dossie}
    ids = [n.chave for n in [*m.nos, *m.saldos] if n.label != "Documento"]
    return [
        Comando(
            "MATCH (n:Contribuinte {carga: $dono, escopo_carga: $dossie}) "
            # Booleano por label: Documento não tem id (n.id IN $ids daria null e o
            # documento antigo escaparia da retirada).
            "WHERE CASE WHEN n:Documento THEN n.hash <> $documento "
            "ELSE NOT coalesce(n.id IN $ids, false) END "
            "SET n.carga = null, n.retirado_de = $dono, n.retirado_da_carga = $versao_carga",
            {**escopo, "ids": ids, "documento": m.documento},
        ),
        Comando(
            "MATCH (n:Contribuinte {retirado_da_carga: $versao_carga, retirado_de: $dono})"
            "-[r {carga: $dono}]-() DELETE r",
            dict(escopo),
        ),
        Comando(
            "MATCH (n:Contribuinte {retirado_da_carga: $versao_carga, retirado_de: $dono}) "
            "WHERE NOT EXISTS { (n)--() } DELETE n",
            dict(escopo),
        ),
        Comando(
            "MATCH (x:Contribuinte {escopo_carga: $dossie})-[r {carga: $dono}]-() "
            "WHERE r.versao_carga <> $versao_carga WITH DISTINCT r DELETE r",
            dict(escopo),
        ),
    ]


def plano_declaracao(m: Mapeado, ambiente: str) -> dict[str, Any]:
    comandos = [
        _comando_saldos(m),
        *_comandos_documento(m),
        *comandos_merge(
            [n for n in m.nos if n.label != "Documento"],
            m.rels,
            extras={"carga": DONO},
            chaves=CHAVES_SINTETICAS if m.sintetico else None,
            externos=[
                *m.externos,
                *(("Saldo", s.chave) for s in m.saldos),
                ("Documento", m.documento),
            ],
            dono=DONO,
        ),
    ]
    return plano(
        comandos,
        ambiente=ambiente,
        versao_carga=m.versao_carga,
        controle=f"{DONO}:{m.dossie}",
        varredura=_varredura(m),
        antes=_guardas(m),
    )
