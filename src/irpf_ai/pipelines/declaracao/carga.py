"""Declaração lida pelo parser (#18) → Grafo 2 (:Contribuinte). Determinístico, sem LLM.

- Só ``status == "ok"`` carrega: ``revisao`` e ``sem_texto`` levantam ``NaoCarregavelError``.
- Um ``Dossie`` por titular e exercício (``DEC-<exercício>-<pessoa>``): a declaração do
  exercício anterior fica como referência para o Verificador (saldos de abertura, V09).
- Pessoas físicas pelo HMAC do CPF (``id_pseudonimo``). No modo sintético, pelo id estável do
  #11 (``SINT-PF-<chave>``): todo CPF precisa ser de uma pessoa da especificação, senão aborta
  (é assim que dado real nunca entra marcado como sintético). Nome de pessoa física nunca entra.
- Aborta se sobrar CPF ou o nome do titular em qualquer texto que iria para o grafo.
- Dono explícito ``carga = declaracao``: guardas antes, varredura só dentro do dossiê depois
  (ADR 0006). Pessoas e empresas são compartilhadas: criadas se faltarem, nunca regravadas.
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

from irpf_ai.core.security import cpf_valido, normalizar_cpf
from irpf_ai.pipelines.carga import CHAVES, Comando, No, Rel, comandos_merge, plano
from irpf_ai.pipelines.declaracao.parser import DeclaracaoExtraida
from irpf_ai.pipelines.sinteticos import PREFIXO, Spec, cpf_sintetico

DONO = "declaracao"
VERSAO_MAPEAMENTO = "1"
MAPEAMENTO_PADRAO = Path("data/seed/declaracao/mapeamento.yaml")
TIPO_DOCUMENTO = "TD-DECLARACAO-ANTERIOR"
CHAVES_SINTETICAS = {"PessoaFisica": "id_sintetico"}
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


_CPF_FORMATADO = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
_ONZE_DIGITOS = re.compile(r"(?<!\d)\d{11}(?!\d)")


def _textos(nos: Iterable[No], rels: Iterable[Rel]) -> Iterable[str]:
    for props in [*(n.props for n in nos), *(r.props for r in rels)]:
        for k, v in props.items():
            if isinstance(v, str) and k not in _GERADAS:
                yield v


def verificar_pii(nos: Iterable[No], rels: Iterable[Rel], nome: str) -> None:
    """Nenhum CPF (formatado ou em 11 dígitos válidos) e nem o nome do titular (completo ou
    primeiro + último) em texto que iria para o grafo."""
    tokens = _palavras(nome).split()
    alvos = {" ".join(tokens)} | ({f"{tokens[0]} {tokens[-1]}"} if len(tokens) > 1 else set())
    padroes = [re.compile(rf"(?<![A-Z0-9]){re.escape(a)}(?![A-Z0-9])") for a in alvos if a]
    for texto in _textos(nos, rels):
        if _CPF_FORMATADO.search(texto) or any(cpf_valido(x) for x in _ONZE_DIGITOS.findall(texto)):
            raise NaoCarregavelError("CPF em claro em texto que iria para o grafo")
        if any(p.search(_palavras(texto)) for p in padroes):
            raise NaoCarregavelError("nome do titular em claro em texto que iria para o grafo")


# ------------------------------------------------------------------- mapeamento


@dataclass(frozen=True)
class Mapeado:
    dossie: str
    documento: str
    versao_carga: str
    sintetico: bool
    nos: list[No]  # desta carga (dono)
    compartilhados: list[No]  # pessoas e empresas: criadas se faltarem, nunca regravadas
    rels: list[Rel]
    itens_sem_tipo: int


def _valor(v: Decimal) -> float:
    return float(v)


def _resumo(texto: str) -> str:
    return hashlib.sha256(_palavras(texto).encode()).hexdigest()[:10]


def _digitos(doc: str) -> str:
    return re.sub(r"\D", "", doc)


class _Mapeador:
    def __init__(
        self,
        d: DeclaracaoExtraida,
        pdf_hash: str,
        pseudonimizar: Callable[[str], str],
        m: Mapeamento,
        sinteticos: Mapping[str, str] | None,
    ) -> None:
        self.d, self.m, self.doc = d, m, pdf_hash
        self.pseudonimizar, self.sinteticos = pseudonimizar, sinteticos
        self.nos: list[No] = []
        self.pessoas: dict[str, No] = {}
        self.empresas: dict[str, No] = {}
        self.rels: list[Rel] = []
        self.sem_tipo = 0
        self.vistos: Counter[str] = Counter()
        self.dossie: tuple[str, str] = ("Dossie", "")
        self.titular: tuple[str, str] = ("PessoaFisica", "")

    def pessoa(self, cpf: str) -> tuple[str, str]:
        digitos = normalizar_cpf(cpf)
        pseudo = self.pseudonimizar(digitos)
        props: dict[str, Any] = {"id_pseudonimo": pseudo}
        if self.sinteticos is None:
            chave = pseudo
        else:
            sid = self.sinteticos.get(digitos)
            if sid is None:
                raise NaoCarregavelError(
                    "modo sintético: CPF fora da especificação do #11 (pode ser dado real)"
                )
            chave = sid
            props |= {"id_sintetico": sid, "sintetico": True}
        self.pessoas.setdefault(chave, No("PessoaFisica", chave, props))
        return ("PessoaFisica", chave)

    def empresa(self, cnpj: str, nome: str) -> tuple[str, str]:
        chave = _digitos(cnpj)
        props: dict[str, Any] = {"cnpj": chave, "nome": nome}
        if self.sinteticos is not None:
            props["sintetico"] = True
        self.empresas.setdefault(chave, No("PessoaJuridica", chave, props))
        return ("PessoaJuridica", chave)

    def no(self, label: str, chave: str, props: dict[str, Any]) -> tuple[str, str]:
        self.nos.append(No(label, chave, {k: v for k, v in props.items() if v is not None}))
        return (label, chave)

    def origem(self, de: tuple[str, str], pagina: int) -> None:
        props = {"pagina": pagina, "confianca": 1.0}  # texto do programa, não OCR
        self.rels.append(Rel("EXTRAIDO_DE", de, ("Documento", self.doc), props))

    def saldo(self, item: tuple[str, str], ano: int, valor: Decimal, pagina: int) -> None:
        data = f"{ano}-12-31"
        sid = f"{item[1]}/saldo/{data}/declaracao"
        props = {"id": sid, "data": data, "valor": _valor(valor), "moeda": "BRL",
                 "base": "custo", "fonte_dado": "declaracao"}  # fmt: skip
        ref = self.no("Saldo", sid, props)
        self.rels.append(Rel("TEM_SALDO", item, ref))
        self.origem(ref, pagina)

    def fato(self, fid: str, props: dict[str, Any], pagina: int) -> tuple[str, str]:
        ref = self.no("FatoFiscal", fid, {"id": fid, **props})
        self.rels.append(Rel("CONTEM", self.dossie, ref))
        self.rels.append(Rel("BENEFICIARIO", ref, self.titular))
        self.origem(ref, pagina)
        return ref

    def unico(self, base: str) -> str:
        """Chave por conteúdo, não por ordem: retirar um item não renumera os outros (e um
        vínculo externo nunca passa a apontar para outro item). Repetição ganha sufixo."""
        self.vistos[base] += 1
        return base if self.vistos[base] == 1 else f"{base}-{self.vistos[base]}"

    def mapear(self) -> tuple[str, int]:
        d = self.d
        if d.exercicio is None or d.ano_calendario is None or d.cpf is None:
            raise NaoCarregavelError("identificação incompleta")
        ac = d.ano_calendario
        self.titular = self.pessoa(d.cpf)
        pessoa = str(self.titular[1])
        sufixo = (
            pessoa.removeprefix(f"{PREFIXO}PF-") if self.sinteticos is not None else pessoa[:16]
        )
        prefixo = PREFIXO if self.sinteticos is not None else ""
        did = f"{prefixo}DEC-{d.exercicio}-{sufixo}"
        dossie_props = {"id": did, "exercicio": d.exercicio, "ano_calendario": ac,
                        "status": "referencia", "origem": "declaracao"}  # fmt: skip
        self.dossie = self.no("Dossie", did, dossie_props)
        self.rels.append(Rel("TITULAR_DE", self.titular, self.dossie))
        doc_props = {"hash": self.doc, "tipo_codigo": TIPO_DOCUMENTO, "ano_calendario": ac,
                     "exercicio": d.exercicio,
                     "descricao": f"Declaração de Ajuste Anual do exercício {d.exercicio}"}  # fmt: skip
        doc = self.no("Documento", self.doc, doc_props)
        self.rels += [Rel("INTEGRA", doc, self.dossie), Rel("EM_NOME_DE", doc, self.titular)]
        for dep in d.dependentes:
            self.rels.append(Rel("DEPENDENTE_EM", self.pessoa(dep.cpf), self.dossie,
                                 {"codigo": dep.codigo}))  # fmt: skip
        for b in d.bens:
            iso = pais_iso(self.m, b.pais_codigo, b.pais_nome)
            tipo = tipo_item(self.m, b.grupo, b.codigo, exterior=iso != "BR")
            self.sem_tipo += tipo is None
            iid = self.unico(f"{did}/bem/{b.grupo}{b.codigo}-{_resumo(b.discriminacao)}")
            item = self.no("ItemPatrimonial", iid, {
                "id": iid, "tipo_codigo": tipo, "natureza": "ativo", "identificador":
                b.discriminacao, "pais": iso, "grupo_receita": b.grupo, "codigo_receita": b.codigo,
            })  # fmt: skip
            self.rels.append(Rel("POSSUI", self.titular, item, {"percentual": 100.0}))
            self.rels.append(Rel("REFERE_SE_A", doc, item))
            self.saldo(item, ac - 1, b.saldo_anterior, b.pagina)
            self.saldo(item, ac, b.saldo_atual, b.pagina)
        for dv in d.dividas:
            iid = self.unico(f"{did}/divida/{dv.codigo}-{_resumo(dv.discriminacao)}")
            item = self.no("ItemPatrimonial", iid, {
                "id": iid, "tipo_codigo": self.m.dividas, "natureza": "passivo",
                "identificador": dv.discriminacao, "codigo_receita": dv.codigo,
            })  # fmt: skip
            self.rels.append(Rel("POSSUI", self.titular, item, {"percentual": 100.0}))
            self.rels.append(Rel("REFERE_SE_A", doc, item))
            self.saldo(item, ac - 1, dv.saldo_anterior, dv.pagina)
            self.saldo(item, ac, dv.saldo_atual, dv.pagina)
            if dv.pago_no_ano:
                self.fato(f"{iid}/pago", {"natureza": "pagamento_divida",
                                          "valor": _valor(dv.pago_no_ano)}, dv.pagina)  # fmt: skip
        for r in d.rendimentos_pj:
            fid = self.unico(f"{did}/fato/rendimento-pj/{_digitos(r.cnpj)}")
            ref = self.fato(fid, {
                "natureza": "rendimento_tributavel_pj", "valor": _valor(r.rendimentos),
                "imposto": _valor(r.imposto_retido),
                "contribuicao_previdenciaria": _valor(r.previdencia),
                "decimo_terceiro": _valor(r.decimo_terceiro),
                "imposto_decimo_terceiro": _valor(r.irrf_decimo_terceiro),
            }, r.pagina)  # fmt: skip
            self.rels.append(Rel("CONTRAPARTE", ref, self.empresa(r.cnpj, r.fonte)))
        for p in d.pagamentos:
            pf = len(_digitos(p.documento)) == 11  # nome de pessoa física nunca entra
            parte = self.pessoa(p.documento) if pf else self.empresa(p.documento, p.beneficiario)
            # Contraparte pela chave do grafo (CNPJ ou pseudônimo), nunca pelo CPF.
            fid = self.unico(f"{did}/fato/pagamento/{p.codigo}-{_resumo(str(parte[1]))}")
            ref = self.fato(fid, {
                "natureza": "pagamento_dedutivel", "codigo": p.codigo, "valor": _valor(p.valor_pago),
                "parcela_nao_dedutivel": _valor(p.parcela_nao_dedutivel),
            }, p.pagina)  # fmt: skip
            self.rels.append(Rel("CONTRAPARTE", ref, parte))
        return did, self.sem_tipo


def _versao(nos: list[No], rels: list[Rel], sintetico: bool) -> str:
    """Hash do conteúdo, sem o pseudônimo (que muda com a chave do ambiente)."""
    conteudo = [
        [n.label, n.chave, {k: v for k, v in n.props.items() if k != "id_pseudonimo"}] for n in nos
    ] + [[r.tipo, r.de, r.para, dict(r.props)] for r in rels]
    bruto = json.dumps([VERSAO_MAPEAMENTO, sintetico, conteudo], sort_keys=True, default=str)
    return "decl-" + hashlib.sha256(bruto.encode()).hexdigest()[:12]


def mapear(
    d: DeclaracaoExtraida,
    pdf_hash: str,
    *,
    pseudonimizar: Callable[[str], str],
    mapeamento: Mapeamento,
    sinteticos: Mapping[str, str] | None = None,
) -> Mapeado:
    """Declaração ``ok`` → nós e relações. Aborta antes de qualquer escrita se algo falhar."""
    if d.status != "ok":
        raise NaoCarregavelError(f"status {d.status}: só declaração 'ok' carrega")
    if d.exercicio is None or d.ano_calendario is None or d.cpf is None:
        raise NaoCarregavelError("identificação incompleta (exercício, ano-calendário ou CPF)")
    if not d.nome:
        raise NaoCarregavelError(
            "nome do titular não lido: sem ele não há como provar que não sobrou em claro"
        )
    mp = _Mapeador(d, pdf_hash, pseudonimizar, mapeamento, sinteticos)
    dossie, sem_tipo = mp.mapear()
    compartilhados = [*mp.pessoas.values(), *mp.empresas.values()]
    verificar_pii([*mp.nos, *compartilhados], mp.rels, d.nome)
    nos_versao = [*mp.nos, *compartilhados]
    return Mapeado(
        dossie=dossie,
        documento=pdf_hash,
        versao_carga=_versao(nos_versao, mp.rels, sinteticos is not None),
        sintetico=sinteticos is not None,
        nos=mp.nos,
        compartilhados=compartilhados,
        rels=mp.rels,
        itens_sem_tipo=sem_tipo,
    )


# ------------------------------------------------------------------------ plano


def _prop(label: str, sintetico: bool) -> str:
    return (CHAVES_SINTETICAS if sintetico else {}).get(label, CHAVES[label][1])


def _guardas(m: Mapeado) -> list[Comando]:
    """Antes de escrever: (1) nó desta carga com outra origem (marca de outra carga, ou sem
    marca e nunca retirado por esta) aborta; (2) real ou sintético com a mesma chave aborta."""
    comandos: list[Comando] = []
    proprios: dict[str, list[Any]] = defaultdict(list)
    for n in m.nos:
        proprios[n.label].append(n.chave)
    for label, valores in sorted(proprios.items()):
        comandos.append(Comando(
            f"UNWIND $valores AS v MATCH (n:{label} {{{CHAVES[label][1]}: v}}) "
            "WHERE coalesce(n.carga, n.retirado_de, '') <> $dono RETURN count(n) AS colisoes",
            {"valores": valores, "dono": DONO, "alvo": f"{label} de outra origem"},
            guarda=True,
        ))  # fmt: skip
    escopo: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for n in [*m.nos, *m.compartilhados]:
        escopo[(n.label, _prop(n.label, m.sintetico))].append(n.chave)
        if n.label == "PessoaFisica":
            escopo[("PessoaFisica", "id_pseudonimo")].append(n.props["id_pseudonimo"])
    for (label, prop), valores in sorted(escopo.items()):
        comandos.append(Comando(
            f"UNWIND $valores AS v MATCH (n:{label} {{{prop}: v}}) "
            "WHERE coalesce(n.sintetico, false) <> $sintetico RETURN count(n) AS colisoes",
            {"valores": valores, "sintetico": m.sintetico,
             "alvo": f"{label}.{prop} do outro escopo (real ou sintético)"},
            guarda=True,
        ))  # fmt: skip
    return comandos


def _compartilhados(m: Mapeado) -> list[Comando]:
    """Pessoas e empresas: ``ON CREATE`` só. Se já existem (do #11 ou de outra declaração),
    nada muda nelas; a marca ``carga`` de quem criou some se outra carga as assumir."""
    por_label: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n in m.compartilhados:
        por_label[n.label].append({"chave": n.chave, "props": dict(n.props)})
    return [
        Comando(
            f"UNWIND $linhas AS l MERGE (n:{label} {{{_prop(label, m.sintetico)}: l.chave}}) "
            "ON CREATE SET n += l.props, n:Contribuinte, n.carga = $dono, "
            "n.versao_carga = $versao_carga",
            {"linhas": linhas, "dono": DONO},
        )
        for label, linhas in sorted(por_label.items())
    ]


def _varredura(m: Mapeado) -> list[Comando]:
    """Só dentro deste dossiê e só o que é desta carga. Nó que saiu da declaração perde as
    relações desta carga; se sobrar vínculo de outra carga, fica sem a marca (``retirado_de``),
    senão é apagado. Depois, relações desta carga que esta versão não regravou."""
    escopo = {"dono": DONO, "dossie": m.dossie, "prefixo": f"{m.dossie}/",
              "documento": m.documento}  # fmt: skip
    ids = [n.chave for n in m.nos if n.label != "Documento"]
    return [
        Comando(
            "MATCH (n:Contribuinte {carga: $dono}) "
            "WHERE (NOT n:Documento AND (n.id = $dossie OR n.id STARTS WITH $prefixo) "
            "AND NOT n.id IN $ids) OR (n:Documento AND n.hash <> $documento AND "
            "EXISTS { (n)-[:INTEGRA {carga: $dono}]->(:Dossie {id: $dossie}) }) "
            "SET n.carga = null, n.retirado_de = $dono, n.retirado_da_carga = $versao_carga",
            {**escopo, "ids": ids},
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
            "MATCH (x:Contribuinte) WHERE x.id = $dossie OR x.id STARTS WITH $prefixo "
            "OR x.hash = $documento "
            "MATCH (x)-[r {carga: $dono}]-() WHERE r.versao_carga <> $versao_carga "
            "WITH DISTINCT r DELETE r",
            dict(escopo),
        ),
    ]


def plano_declaracao(m: Mapeado, ambiente: str) -> dict[str, Any]:
    extras: dict[str, Any] = {"carga": DONO}
    if m.sintetico:
        extras["sintetico"] = True
    comandos = [
        *_compartilhados(m),
        *comandos_merge(
            m.nos,
            m.rels,
            extras=extras,
            chaves=CHAVES_SINTETICAS if m.sintetico else None,
            externos=[(n.label, n.chave) for n in m.compartilhados],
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
