"""Declaração ENTREGUE do próprio ano (DBK pseudonimizado, #340) → Grafo 2. ADR 0017.

Estende o ADR 0006 só para a declaração entregue do mesmo ano-calendário do dossiê. Sem LLM.

- Um ``Dossie`` por titular, com o id ``CT-1NN`` dado pelo manifesto local (o mapa para o dossiê de
  origem nunca entra aqui). Status ``aberto`` e ``documentos_carregados = false``: os documentos de
  comprovação ainda não entraram (combinado com o Sinapse; ausente vale true).
- O DBK vira ``Documento`` ``TD-DECLARACAO-ENTREGUE``. A chave é o sha256 do JSON pseudonimizado
  (``serializar``), por isso muda com a chave do ambiente. Ele ``INTEGRA`` o dossiê e fica
  ``EM_NOME_DE`` o titular.
- Titular e dependentes são ``PessoaFisica {id_pseudonimo, rotulo}``, com o HMAC que o #340 já
  calculou com a chave do destino. Nome nunca entra. A pessoa é a única coisa compartilhada entre
  dossiês (a mesma identidade pode ser titular num e dependente noutro).
- Toda chave própria leva o dossiê e a versão (``<CT>/<versão>/...``, a versão pelo hash do
  documento, sem algarismos): nenhum item, fonte ou pagamento de um titular se funde com o de outro,
  nem uma versão com outra (regra do Maestro na rodada 1 do #346).
- Bens e dívidas viram ``ItemPatrimonial``, com ``tipo_codigo`` pela tabela exata grupo/código →
  ``TipoItem``; sem tipo no núcleo fica nulo (candidato). Saldos de 31/12 dos dois anos com
  ``fonte_dado = declaracao`` e ``EXTRAIDO_DE`` o documento.
- Rendimentos de PJ e pagamentos viram ``FatoFiscal`` com ``fonte_dado = declaracao``, o código
  exato da Receita e a ``secao`` (número da ``SecaoDeclaracao``). A fonte ou o beneficiário fica no
  próprio fato (``contraparte_cnpj`` e ``contraparte_nome``, ou ``contraparte_pseudonimo``); só a
  pessoa da família na carga ganha ``CONTRAPARTE``.
- Uma carga só para todos os dossiês do manifesto (``carga = declaracao_entregue``). Os nós
  próprios levam ``escopo_carga = <dossiê>``. A carga é SÓ ADITIVA, em todo ambiente (rodada 3 do
  #346): nada é retirado nem apagado; dossiê fora do manifesto fica intocado; o dossiê ligado a um
  titular e exercício nunca troca de dono nem de versão. Guardas recusam, também contra o grafo,
  outro titular ou exercício no dossiê, outro dossiê do titular no exercício e outra versão no
  dossiê. Remoção, só depois, declarada e autorizada.
- Uma trava comum serializa as cargas deste dono antes de qualquer leitura das guardas.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from irpf_ai.core.security import cnpj_valido
from irpf_ai.pipelines.carga import (
    CHAVES,
    Comando,
    No,
    Ponta,
    Rel,
    comandos_merge,
    guardas_dono,
    guardas_existencia,
    plano,
)
from irpf_ai.pipelines.declaracao.carga import Mapeamento, NaoCarregavelError, tipo_item
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    Dicionario,
    Pseudonimizada,
    ResiduoError,
    conferir,
    serializar,
)

DONO = "declaracao_entregue"
TIPO_DOCUMENTO = "TD-DECLARACAO-ENTREGUE"
STATUS_DOSSIE = "aberto"
RENDIMENTO_PJ, PAGAMENTO = "rendimento_tributavel_pj", "pagamento_dedutivel"
SECAO = {RENDIMENTO_PJ: 3, PAGAMENTO: 9}  # SecaoDeclaracao.numero
ID_DOSSIE = re.compile(r"^CT-1\d{2}$")
_HMAC = re.compile(r"^[0-9a-f]{64}$")
_PROPRIOS = ("Dossie", "Documento", "ItemPatrimonial", "Saldo", "FatoFiscal")
_SOMANDO = ("Dossie", "PessoaFisica")  # SET +=: outras etapas também gravam neles
_COMPARTILHADOS = ("PessoaFisica",)  # a identidade (HMAC): a mesma pessoa em vários dossiês
# Na conferência: o hash ou pseudônimo de 64 hex vira marcador sem algarismo, só nos campos de hash.
_HASH = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
_HASH_EM_QUALQUER_CAIXA = re.compile(r"[0-9A-Fa-f]{64,}")  # o que sobra depois do marcador
# Campos em que o código grava hash ou pseudônimo de 64 hex: só neles o valor exato vira marcador
# na conferência do plano (#357). Em qualquer outro campo, 64 algarismos são resíduo.
_CAMPOS_DE_HASH = frozenset(
    {"hash", "chave", "de", "para", "documento", "id", "id_pseudonimo", "contraparte_pseudonimo",
     "titular", "valores"}
)  # fmt: skip


@dataclass(frozen=True)
class Entrada:
    """Um titular do manifesto: o id do dossiê e a saída do #340 com a chave do destino."""

    dossie: str
    resultado: Pseudonimizada = field(repr=False)


@dataclass(frozen=True)
class Mapeado:
    nos: list[No]
    rels: list[Rel]
    versao_carga: str
    resumo: dict[str, dict[str, int]]  # por dossiê: só contagens
    dicionarios: list[Dicionario] = field(repr=False)
    # Por dossiê: o titular, o exercício e o documento (as guardas entre cargas).
    vinculos: list[dict[str, Any]] = field(default_factory=list, repr=False)
    # Os CNPJs que entraram em ``contraparte_cnpj`` com o TIPO vindo da origem (#354).
    cnpjs: frozenset[str] = field(default_factory=frozenset, repr=False)


def _letras(texto: str, n: int = 10) -> str:
    """Sufixo por conteúdo sem algarismos: um id gerado nunca forma CPF com o vizinho."""
    h = hashlib.sha256(texto.encode()).hexdigest()[:n]
    return "".join("ghijklmnop"[int(c)] if c.isdigit() else c for c in h)


def _valor(v: Decimal) -> float:
    return float(v)


# O CNPJ como o #340 o entrega quando o tipo veio da origem: o registro 21 só admite CNPJ e, no
# 26, só o indicador IN_TIPO_CPF_CNPJ = 2 sai pontuado assim (o CPF, indicador 1, sai em HMAC).
_CNPJ_DE_ORIGEM = re.compile(r"[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}")


def _cnpj(documento: str) -> str:
    """O CNPJ como o Extrator grava em ``contraparte_cnpj``: só letras e algarismos. Só entra o
    que o #340 entregou como CNPJ (#354); o DV de CNPJ sozinho não basta: um CPF com zeros à
    esquerda pode passar nele."""
    if not (_CNPJ_DE_ORIGEM.fullmatch(documento) and cnpj_valido(documento)):
        raise NaoCarregavelError("CNPJ sem o tipo confirmado pela origem")
    return re.sub(r"[^0-9A-Z]", "", documento.upper())


def pais_iso(m: Mapeamento, codigo: str | None) -> str:
    """O DBK traz só o código do país: ele precisa estar na tabela, senão a carga recusa."""
    pais = m.paises.get(codigo or "")
    if pais is None:
        raise NaoCarregavelError(f"país {codigo or '(vazio)'} sem mapeamento na tabela de países")
    return pais.iso2


class _Mapeador:
    """Cada nó próprio tem na chave o dossiê e a versão (``<CT>/<versão>/...``): nada de um titular
    se funde com o de outro, nem uma versão com outra. Só a pessoa (HMAC) é compartilhada."""

    def __init__(self, m: Mapeamento, familia: set[str]) -> None:
        self.m = m
        self.familia = familia  # titulares e dependentes da carga: a pessoa vira nó
        self.nos: list[No] = []
        self.rels: list[Rel] = []
        self.pessoas: dict[str, tuple[int, str]] = {}  # HMAC → (prioridade, rótulo)
        self.resumo: dict[str, dict[str, int]] = {}
        self.vinculos: list[dict[str, Any]] = []
        self.cnpjs: set[str] = set()

    def cnpj(self, documento: str) -> str:
        valor = _cnpj(documento)
        self.cnpjs.add(valor)
        return valor

    def pessoa(self, hmac: str, prioridade: int, rotulo: str) -> tuple[str, str]:
        if not _HMAC.match(hmac):
            raise NaoCarregavelError("pessoa sem pseudônimo válido")
        atual = self.pessoas.get(hmac)
        if atual is None or prioridade < atual[0]:
            self.pessoas[hmac] = (prioridade, rotulo)
        return ("PessoaFisica", hmac)

    def declaracao(self, e: Entrada) -> None:
        d, ct = e.resultado.declaracao, e.dossie
        if d.exercicio is None or d.ano_calendario is None or d.cpf is None:
            raise NaoCarregavelError(f"{ct}: identificação incompleta")  # _validar já barra
        ac, marca = d.ano_calendario, {"escopo_carga": ct}
        vistos: Counter[str] = Counter()

        def unico(base: str) -> str:
            vistos[base] += 1
            return base if vistos[base] == 1 else f"{base}-{vistos[base]}"

        doc_hash = hashlib.sha256(serializar(e.resultado)).hexdigest()
        base = f"{ct}/{_letras(doc_hash, 8)}"  # dossiê e versão em toda chave própria
        doc, dossie = ("Documento", doc_hash), ("Dossie", ct)
        titular = self.pessoa(d.cpf, 0, f"{ct}/TITULAR")
        self.vinculos.append(
            {"ct": ct, "titular": d.cpf, "exercicio": d.exercicio, "documento": doc_hash}
        )
        self.nos += [
            No("Dossie", ct, {"id": ct, "exercicio": d.exercicio, "ano_calendario": ac,
                              **marca}),
            No("Documento", doc_hash, {"hash": doc_hash, "tipo_codigo": TIPO_DOCUMENTO,
                                       "ano_calendario": ac, "exercicio": d.exercicio,
                                       "descricao": "Declaração de Ajuste Anual entregue "
                                                    f"(exercício {d.exercicio})", **marca}),
        ]  # fmt: skip
        self.rels += [
            Rel("TITULAR_DE", titular, dossie),
            Rel("INTEGRA", doc, dossie),
            Rel("EM_NOME_DE", doc, titular),
        ]
        c: Counter[str] = Counter()
        for n, dep in enumerate(d.dependentes, start=1):
            if not dep.cpf:
                c["dependentes_sem_cpf"] += 1
                continue
            ref = self.pessoa(dep.cpf, 1, f"{ct}/DEPENDENTE-{n}")
            self.rels.append(Rel("DEPENDENTE_EM", ref, dossie, {"codigo_relacao": dep.codigo}))
            c["dependentes"] += 1

        def item(natureza: str, tipo: str, texto: str, props: dict[str, Any], pagina: int,
                 saldos: tuple[Decimal, Decimal]) -> None:  # fmt: skip
            iid = unico(f"{base}/{tipo}-{_letras(texto)}")
            todas = {"id": iid, "natureza": natureza, "identificador": texto, **props, **marca}
            self.nos.append(No("ItemPatrimonial", iid, {k: v for k, v in todas.items()
                                                        if v is not None}))  # fmt: skip
            ref = ("ItemPatrimonial", iid)
            self.rels += [Rel("POSSUI", titular, ref, {"percentual": 100.0}),
                          Rel("REFERE_SE_A", doc, ref)]  # fmt: skip
            for ano, valor in zip((ac - 1, ac), saldos, strict=True):
                data = f"{ano}-12-31"
                sid = f"{iid}/saldo/{data}/declaracao"
                self.nos.append(No("Saldo", sid, {"id": sid, "data": data, "valor": _valor(valor),
                                                  "moeda": "BRL", "base": "custo",
                                                  "fonte_dado": "declaracao", **marca}))  # fmt: skip
                self.rels += [
                    Rel("TEM_SALDO", ref, ("Saldo", sid)),
                    Rel("EXTRAIDO_DE", ("Saldo", sid), doc, {"pagina": pagina, "confianca": 1.0}),
                ]

        for b in d.bens:
            iso = pais_iso(self.m, b.pais_codigo)
            tipo = tipo_item(self.m, b.grupo, b.codigo, exterior=iso != "BR")
            c["bens"] += 1
            c["itens_sem_tipo"] += tipo is None
            item("ativo", f"bem/{b.grupo}{b.codigo}", b.discriminacao,
                 {"tipo_codigo": tipo, "pais": iso, "grupo_receita": b.grupo,
                  "codigo_receita": b.codigo}, b.pagina, (b.saldo_anterior, b.saldo_atual))  # fmt: skip
        for dv in d.dividas:
            c["dividas"] += 1
            item("passivo", f"divida/{dv.codigo}", dv.discriminacao,
                 {"tipo_codigo": self.m.dividas, "codigo_receita": dv.codigo}, dv.pagina,
                 (dv.saldo_anterior, dv.saldo_atual))  # fmt: skip

        def fato(tipo: str, props: dict[str, Any], contraparte: tuple[str, str] | None,
                 pagina: int, conteudo: str) -> None:  # fmt: skip
            fid = unico(f"{base}/fato/{tipo}-{_letras(conteudo)}")
            ref = ("FatoFiscal", fid)
            self.nos.append(No("FatoFiscal", fid, {"id": fid, "fonte_dado": "declaracao",
                                                   "ano_calendario": ac,
                                                   "secao": SECAO[props["natureza"]], **props,
                                                   **marca}))  # fmt: skip
            self.rels += [
                Rel("CONTEM", dossie, ref),
                Rel("BENEFICIARIO", ref, titular),
                Rel("EXTRAIDO_DE", ref, doc, {"pagina": pagina, "confianca": 1.0}),
            ]
            if contraparte is not None:  # só pessoa da família na carga (C6, operações)
                self.rels.append(Rel("CONTRAPARTE", ref, contraparte))

        for r in d.rendimentos_pj:
            if not r.cnpj:
                raise NaoCarregavelError("rendimento de PJ sem CNPJ válido")
            c["rendimentos_pj"] += 1
            fato("rendimento-pj", {"natureza": RENDIMENTO_PJ, "valor": _valor(r.rendimentos),
                                   "imposto": _valor(r.imposto_retido),
                                   "previdencia": _valor(r.previdencia),
                                   "decimo_terceiro": _valor(r.decimo_terceiro),
                                   "irrf_decimo_terceiro": _valor(r.irrf_decimo_terceiro),
                                   "contraparte_cnpj": self.cnpj(r.cnpj),
                                   "contraparte_nome": r.fonte},
                 None, r.pagina, f"{r.cnpj}|{r.rendimentos}")  # fmt: skip
        for p in d.pagamentos:
            props: dict[str, Any] = {"natureza": PAGAMENTO, "codigo": p.codigo,
                                     "valor": _valor(p.valor_pago),
                                     "parcela_nao_dedutivel": _valor(p.parcela_nao_dedutivel)}  # fmt: skip
            parte: tuple[str, str] | None = None
            if _HMAC.match(p.documento):
                props["contraparte_pseudonimo"] = p.documento
                if p.documento in self.familia:
                    parte = ("PessoaFisica", p.documento)
            elif p.documento:
                props |= {"contraparte_cnpj": self.cnpj(p.documento),
                          "contraparte_nome": p.beneficiario}  # fmt: skip
            else:
                raise NaoCarregavelError("pagamento sem documento válido")
            c["pagamentos"] += 1
            fato(f"pagamento/{p.codigo}", props, parte, p.pagina,
                 f"{p.documento}|{p.beneficiario}|{p.valor_pago}")  # fmt: skip
        self.resumo[ct] = dict(c)

    def compartilhados(self) -> None:
        for hmac, (_, rotulo) in sorted(self.pessoas.items()):
            self.nos.append(No("PessoaFisica", hmac, {"id_pseudonimo": hmac, "rotulo": rotulo}))


def _validar(entradas: Sequence[Entrada]) -> None:
    dossies = [e.dossie for e in entradas]
    if not entradas:
        raise NaoCarregavelError("manifesto vazio")
    if len(set(dossies)) != len(dossies):
        raise NaoCarregavelError("id de dossiê repetido no manifesto")
    titulares: set[str] = set()
    for e in entradas:
        if not ID_DOSSIE.match(e.dossie):
            raise NaoCarregavelError("id de dossiê fora do padrão CT-1NN")
        if not isinstance(e.resultado, Pseudonimizada):
            raise NaoCarregavelError("só a saída da pseudonimização (#340) carrega")
        d = e.resultado.declaracao
        if e.resultado.pendencias:
            raise NaoCarregavelError(f"{e.dossie}: pendência de revisão na pseudonimização")
        if d.status != "ok":
            raise NaoCarregavelError(f"{e.dossie}: status {d.status}; só declaração 'ok' carrega")
        if d.exercicio is None or d.ano_calendario is None or not _HMAC.match(d.cpf or ""):
            raise NaoCarregavelError(f"{e.dossie}: identificação incompleta")
        if d.cpf in titulares:
            raise NaoCarregavelError("titular repetido: um DBK por titular e exercício")
        titulares.add(d.cpf or "")
        # A mesma conferência dos bytes finais do #340, antes de qualquer plano.
        sobra = conferir(serializar(e.resultado), e.resultado.dicionario)
        if sobra:
            raise ResiduoError(sobra)


def _versao(nos: Iterable[No], rels: Iterable[Rel]) -> str:
    conteudo: list[Any] = [[n.label, n.chave, dict(n.props)] for n in nos]
    conteudo += [[r.tipo, r.de, r.para, dict(r.props)] for r in rels]
    linhas = sorted(json.dumps(x, sort_keys=True, default=str) for x in conteudo)
    return "entregue-" + _letras("\n".join(linhas), 12)


def mapear(entradas: Sequence[Entrada], mapeamento: Mapeamento) -> Mapeado:
    """Declarações pseudonimizadas → nós e relações. Recusa antes de qualquer escrita. A ordem
    das entradas não muda nada: elas seguem a ordem do id do dossiê."""
    entradas = sorted(entradas, key=lambda e: e.dossie)
    _validar(entradas)
    familia = {
        cpf
        for e in entradas
        for cpf in (
            e.resultado.declaracao.cpf,
            *(x.cpf for x in e.resultado.declaracao.dependentes),
        )
        if cpf
    }
    mp = _Mapeador(mapeamento, familia)
    for e in sorted(entradas, key=lambda x: x.dossie):
        mp.declaracao(e)
    mp.compartilhados()
    return Mapeado(
        nos=mp.nos,
        rels=mp.rels,
        versao_carga=_versao(mp.nos, mp.rels),
        resumo=mp.resumo,
        dicionarios=[e.resultado.dicionario for e in entradas],
        vinculos=mp.vinculos,
        cnpjs=frozenset(mp.cnpjs),
    )


# ---------------------------------------------------------------------------- plano


def normativos(m: Mapeado) -> list[Ponta]:
    """O que o plano cita do Grafo 1 por código exato: o tipo do documento, os ``TipoItem`` e as
    ``SecaoDeclaracao`` dos fatos. Sem eles no destino, a carga não entra (o seed vem antes)."""
    pontas: set[Ponta] = {("TipoDocumento", TIPO_DOCUMENTO)}
    for n in m.nos:
        if n.label == "ItemPatrimonial" and n.props.get("tipo_codigo"):
            pontas.add(("TipoItem", n.props["tipo_codigo"]))
        if n.label == "FatoFiscal":
            pontas.add(("SecaoDeclaracao", n.props["secao"]))
    return sorted(pontas, key=str)


def _trava() -> Comando:
    """Primeiro comando da transação: serializa as cargas deste dono antes das leituras de
    identidade e versão (rodada 2 do #346: duas transações passavam juntas nas guardas).

    A trava é o ``TipoDocumento`` da declaração entregue. Ele existe antes da primeira carga (a
    guarda de existência o exige) e é único por restrição, então a trava vale também na primeira
    carga, o que um ``MERGE`` de nó novo, sem restrição de unicidade, não garante. A escrita toma
    a trava exclusiva até o commit e não deixa nada no Grafo 1 (``SET`` e ``REMOVE`` da mesma
    propriedade). Sem o nó, a guarda de existência recusa logo depois."""
    return Comando(
        "MATCH (t:TipoDocumento {codigo: $td}) SET t.trava_carga = $dono REMOVE t.trava_carga",
        {"td": TIPO_DOCUMENTO, "dono": DONO},
    )


def _guardas_entre_cargas(m: Mapeado) -> list[Comando]:
    """Um titular por dossiê e um dossiê por titular e exercício, também contra o que já está no
    grafo (a pessoa pode ser dependente em outro dossiê). O dossiê que já tem declaração entregue
    de outro hash recusa, em todo ambiente: a carga é só aditiva."""
    params = {"linhas": m.vinculos, "td": TIPO_DOCUMENTO}
    return [
        Comando(
            "UNWIND $linhas AS l MATCH (d:Dossie {id: l.ct}) "
            "WHERE d.exercicio <> l.exercicio OR EXISTS { "
            "MATCH (p:PessoaFisica)-[:TITULAR_DE]->(d) WHERE p.id_pseudonimo <> l.titular } "
            "RETURN count(d) AS colisoes",
            {**params, "alvo": "dossiê de outro titular ou de outro exercício"},
            guarda=True,
        ),
        Comando(
            "UNWIND $linhas AS l "
            "MATCH (:PessoaFisica {id_pseudonimo: l.titular})-[:TITULAR_DE]->(d:Dossie) "
            "WHERE d.exercicio = l.exercicio AND d.id <> l.ct RETURN count(d) AS colisoes",
            {**params, "alvo": "titular com outro dossiê no exercício"},
            guarda=True,
        ),
        Comando(
            "UNWIND $linhas AS l MATCH (doc:Documento {tipo_codigo: $td})-[:INTEGRA]->"
            "(:Dossie {id: l.ct}) WHERE doc.hash <> l.documento RETURN count(doc) AS colisoes",
            {**params, "alvo": "dossiê com outra versão da declaração entregue"},
            guarda=True,
        ),
    ]


def _guardas(m: Mapeado) -> list[Comando]:
    """Depois da trava, aborta se falta no destino um nó do Grafo 1 citado por código; se o
    dossiê ou o titular colide com o que já está no grafo; se um nó do plano já existe com outro
    dono, ou sem dono (nós próprios), ou do escopo sintético (#11)."""
    comandos = [
        _trava(),
        *guardas_existencia(normativos(m)),
        *_guardas_entre_cargas(m),
        *guardas_dono(m.nos, DONO),
    ]
    por_label: dict[str, list[Any]] = defaultdict(list)
    for n in m.nos:
        por_label[n.label].append(n.chave)
    for label, valores in sorted(por_label.items()):
        chave = CHAVES[label][1]
        alheio = "OR n.carga IS NULL " if label in _PROPRIOS else ""
        comandos.append(Comando(
            f"UNWIND $valores AS v MATCH (n:{label} {{{chave}: v}}) "
            f"WHERE coalesce(n.sintetico, false) {alheio}RETURN count(n) AS colisoes",
            {"valores": valores, "dono": DONO, "alvo": f"{label} sintético ou de outra origem"},
            guarda=True,
        ))  # fmt: skip
    return comandos


def plano_entregue(m: Mapeado, ambiente: str) -> dict[str, Any]:
    """Plano numa transação, só aditivo em todo ambiente: sem varredura nem retirada."""
    exatos = [n for n in m.nos if n.label not in _SOMANDO]
    # O rótulo da pessoa só entra na criação: a carga de um subconjunto não rebaixa o rótulo de
    # titular que outra carga deu (só aditiva, rodada 3 do #346).
    somando = [
        No(n.label, n.chave, {k: v for k, v in n.props.items() if k != "rotulo"})
        for n in m.nos
        if n.label in _SOMANDO
    ]
    rotulos = [
        {"id": n.chave, "rotulo": n.props["rotulo"]} for n in m.nos if n.label == "PessoaFisica"
    ]
    dossies = [n.chave for n in m.nos if n.label == "Dossie"]
    comandos = [
        *comandos_merge(exatos, [], extras={"carga": DONO}),
        # Dossiê (outras etapas gravam nele) e pessoas, que podem ser de mais de um dossiê:
        # SET +=, sem apagar o que não é desta carga.
        *comandos_merge(somando, [], extras={"carga": DONO}, substituir=False),
        # Só na criação: depois, o status é de quem conduz o dossiê e a marca é da carga dos
        # documentos (o Sinapse lê ausente como true). A marca é o BOOLEANO false, literal no
        # Cypher: o texto 'false' não aciona o aviso do #345.
        Comando(
            "UNWIND $valores AS v MATCH (n:Dossie {id: v}) "
            "SET n.status = coalesce(n.status, $status), "
            "n.documentos_carregados = coalesce(n.documentos_carregados, false)",
            {"valores": dossies, "status": STATUS_DOSSIE},
        ),
        Comando(
            "UNWIND $linhas AS l MATCH (n:PessoaFisica {id_pseudonimo: l.id}) "
            "SET n.rotulo = coalesce(n.rotulo, l.rotulo)",
            {"linhas": rotulos},
        ),
        *comandos_merge([], m.rels, extras={}, externos=[(n.label, n.chave) for n in m.nos],
                        dono=DONO),
    ]  # fmt: skip
    return plano(
        comandos,
        ambiente=ambiente,
        versao_carga=m.versao_carga,
        controle=DONO,
        varredura=[],
        antes=_guardas(m),
    )


def _neutro(valor: Any, cnpjs: frozenset[str] = frozenset(), campo: str | None = None) -> Any:
    """Só os tokens do JSON que o código gera: número vira 0, e o hash de 64 hex vira marcador só
    nos ``_CAMPOS_DE_HASH``, pelo nome do campo (#357). O valor de ``contraparte_cnpj`` vira
    marcador só se estiver em ``cnpjs``, os CNPJs cujo tipo veio da origem nesta mesma execução
    (#354). Todo outro texto passa inteiro."""
    if isinstance(valor, bool) or valor is None:
        return valor
    if isinstance(valor, int | float):
        return 0
    if isinstance(valor, str):
        if campo == "contraparte_cnpj" and valor in cnpjs:
            return "<cnpj>"
        return "<hash>" if campo in _CAMPOS_DE_HASH and _HASH.fullmatch(valor) else valor
    if isinstance(valor, list):
        return [_neutro(v, cnpjs, campo) for v in valor]
    if isinstance(valor, dict):
        return {k: _neutro(v, cnpjs, k) for k, v in valor.items()}
    raise TypeError(type(valor).__name__)


def _somar(texto: str, dicionarios: Sequence[Dicionario]) -> Counter[str]:
    """A conferência com o dicionário de cada dossiê; no texto livre, os rótulos que esta
    execução gerou em todos eles (#357)."""
    gerados = frozenset().union(*(d.gerados() for d in dicionarios))
    total: Counter[str] = Counter()
    for dic in dicionarios or [Dicionario("")]:
        total |= conferir(texto.encode("utf-8"), dic, gerados)
    return +total


def conferir_plano(
    conteudo: bytes, dicionarios: Sequence[Dicionario], cnpjs: frozenset[str] = frozenset()
) -> Counter[str]:
    """Os bytes do plano (JSON) pela conferência do #340, com o dicionário de cada dossiê. Os
    números, os hashes dos ``_CAMPOS_DE_HASH`` e os CNPJs de origem em ``contraparte_cnpj`` viram
    marcador ANTES (``_neutro``); os textos passam inteiros. Um hash de 64 hex que sobra em
    qualquer outro campo, em qualquer caixa, é resíduo (#357); no campo de hash, só o valor
    inteiro em minúsculas, como o código gera, vira marcador. Conteúdo que não é JSON é recusado
    como resíduo."""
    try:
        dados = json.loads(conteudo)
    except ValueError:
        return Counter({"nao_e_json": 1})
    neutro = json.dumps(_neutro(dados, cnpjs), ensure_ascii=False)
    total = _somar(neutro, dicionarios)
    if fora := len(_HASH_EM_QUALQUER_CAIXA.findall(neutro)):
        total["hash_fora_do_campo_de_hash"] += fora
    return total


def conferir_texto(conteudo: bytes, dicionarios: Sequence[Dicionario]) -> Counter[str]:
    """Texto (o relatório): só os hashes de 64 hex viram marcador; o resto passa inteiro."""
    return _somar(_HASH.sub("<hash>", conteudo.decode("utf-8")), dicionarios)


def serializar_plano(
    p: dict[str, Any], dicionarios: Sequence[Dicionario], cnpjs: frozenset[str] = frozenset()
) -> bytes:
    """Os bytes do plano, só se a conferência der zero (``ResiduoError`` só com contagens)."""
    conteudo = json.dumps(p, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sobra = conferir_plano(conteudo, dicionarios, cnpjs)
    if sobra:
        raise ResiduoError(sobra)
    return conteudo
