"""V15: rendimentos totais acima de R$ 600 mil, sinalização e documentos de suporte (#132).

"Contribuinte com rendimentos totais acima de R$ 600 mil no ano é sinalizado (tributação
mínima) e precisa dos documentos de suporte; a PoC não calcula o imposto" (art. 16-A da Lei
nº 9.250, incluído pela Lei nº 15.270/2025). O limite vem do nó ``Verificacao``
(``limite_brl``); a vigência (``ano_inicio`` 2026) e a base legal são do motor.

**O que soma** (``Decimal``, em código), dos fatos do dossiê fora do e-CAC (o esperado da V01 e
da V08) e do ano-calendário dele. O dossiê é uma declaração: a renda dos dependentes entra, e o
texto diz quanto é, porque a tributação mínima é por pessoa. O § 1º conta "os rendimentos
recebidos no ano-calendário, inclusive os tributados de forma exclusiva ou definitiva e os
isentos" e deduz exclusivamente o que lista:

- **somam** as naturezas de ``SOMA`` (o § 3º, III, desconta o imposto da Lei nº 14.754, então
  os rendimentos dela estão na base);
- **deduzidos:** o ganho de capital (inc. I) e os lucros com ata de lucros apurados até 2025
  (inc. XII), a mesma ata da V14, pela presença, e só com o TipoDocumento dela aprovado;
- **fora, porque não são rendimento:** ``FORA`` (DARF, doação efetuada, pagamento dedutível).

**Cada parcela da soma tem a certeza da fonte dela:**

- **certa:** o fato saiu de documento de um tipo que a V15 CONFRONTA aprovado, ou não tem
  documento (veio da declaração), e o ano é o do dossiê: pela data ou pelo ano do próprio fato,
  ou pelo documento (do ano, ou sem ano);
- **com fonte proposta:** só de documento de tipo com CONFRONTA proposto ou ausente (as
  demonstrações da controlada). Entra na soma, mas não decide sozinha o destino do achado, e o
  documento não é cobrado;
- **em dúvida:** a natureza que a soma não classifica (``AMBIGUOS``: o isento do informe pode
  ser poupança ou LCI, incs. IV a VI; da doação recebida só o adiantamento da legítima ou da
  herança é deduzido, inc. III; ou natureza desconhecida), o fato sem data só com documento de
  outro ano, o beneficiário de fora do dossiê e a renda que pode estar contada duas vezes
  (``_repetidos``: a segunda via do informe; o total anual e os pagamentos datados da mesma
  empresa).

O fato sustentado só por documento de tipo REJEITADO não entra na soma nem é citado, como na
V14.

**Um achado, no ``Dossie``** ("acima" é estrito):

- a parcela certa passa do limite: ``pendente`` quando algum rendimento dela não tem documento
  de suporte do ano (cobrado só o tipo aprovado), senão ``sinalizado`` (atenção humana, não
  pendência; ADR 0014). O texto diz quanto da soma tem fonte proposta e que o limite já passa
  sem ela;
- só passa com a parcela de fonte proposta: o mesmo achado, com os vínculos propostos, e o
  motor o deixa nos sinalizados até o consultor aprovar;
- só passa com a parcela em dúvida: ``inconclusivo``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, Literal, LiteralString

from irpf_ai.checks.verificador.contrato import (
    ATENCAO,
    Achado,
    LeitorGrafo,
    StatusGrafo1,
    Vinculo,
    registrar,
)
from irpf_ai.checks.verificador.regras.fontes import reais
from irpf_ai.checks.verificador.regras.v14 import ATA

INFORME_PJ = "TD-INFORME-RENDIMENTOS-PJ"
INFORME_FINANCEIRO = "TD-INFORME-FINANCEIRO"
EXTRATO_EXTERIOR = "TD-EXTRATO-EXTERIOR"
DEMONSTRACOES = "TD-DEMONSTRACOES-CONTROLADA"
LUCROS = "lucros_dividendos"
LIMITE_PADRAO = Decimal("600000")


@dataclass(frozen=True)
class _Natureza:
    rotulo: str
    suporte: tuple[str, ...]  # o que se cobra quando o fato não tem documento nenhum


SOMA: dict[str, _Natureza] = {
    "rendimento_tributavel_pj": _Natureza("rendimento tributável de PJ", (INFORME_PJ,)),
    "rendimento_exclusivo_pj": _Natureza("rendimento exclusivo de PJ", (INFORME_PJ,)),
    "rendimento_exclusivo": _Natureza("rendimento exclusivo", (INFORME_FINANCEIRO,)),
    LUCROS: _Natureza("lucros e dividendos", (INFORME_PJ, INFORME_FINANCEIRO)),
    "aplicacao_exterior_14754": _Natureza("aplicação no exterior", (EXTRATO_EXTERIOR,)),
    "rendimento_tributavel_pf_exterior": _Natureza(
        "rendimento de pessoa física ou do exterior", (EXTRATO_EXTERIOR,)
    ),
    "lucro_controlada_exterior": _Natureza("lucro de controlada no exterior", (DEMONSTRACOES,)),
}
DEDUZIDOS = frozenset({"ganho_capital"})
AMBIGUOS = frozenset({"rendimento_isento", "doacao_recebida"})
FORA = frozenset({"imposto_pago_darf", "doacao_efetuada", "pagamento_dedutivel"})
MOTIVO_DUVIDA = (
    "o total só passaria do limite com rendimento que a soma do art. 16-A não conta com certeza"
)

Classe = Literal["certa", "proposta", "duvida", "ata"]

CONSULTA: LiteralString = """
MATCH (v:Verificacao:Normativo {codigo: 'V15'})
WHERE coalesce(v.status, 'proposto') <> 'rejeitado'
WITH v,
  COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    RETURN {tipo: td.codigo, status: [coalesce(c.status, 'proposto'),
                                      coalesce(td.status, 'proposto')]} AS x ORDER BY x.tipo
  } AS tipos
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN toString(v.limite_brl) AS limite, tipos, d.ano_calendario AS ano,
  COLLECT {
    MATCH (td:TipoDocumento:Normativo {status: 'rejeitado'}) RETURN td.codigo
  } AS rejeitados,
  EXISTS {
    MATCH (:TipoDocumento:Normativo {codigo: $ata, status: 'aprovado'})
  } AS ata_aprovada,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal)
    WHERE coalesce(f.fonte_dado, 'declaracao') <> $ecac
    RETURN {id: f.id, natureza: f.natureza, valor: toString(f.valor), ano: f.ano_calendario,
            data: toString(f.data_pagamento), periodo: f.periodo,
            cnpjs: [(f)-[:CONTRAPARTE]->(pj:PessoaJuridica) | pj.cnpj],
            pessoas: [(f)-[:BENEFICIARIO]->(pf:PessoaFisica)
                      | {id: pf.id_pseudonimo,
                         titular: EXISTS { (pf)-[:TITULAR_DE]->(d) },
                         dependente: EXISTS { (pf)-[:DEPENDENTE_EM]->(d) }}],
            documentos: COLLECT {
              MATCH (f)-[:EXTRAIDO_DE]->(doc:Documento)-[:INTEGRA]->(d)
              WITH DISTINCT doc
              RETURN {hash: doc.hash, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido),
                      ano: doc.ano_calendario} AS x ORDER BY x.hash
            }} AS fato ORDER BY fato.id
  } AS fatos,
  COLLECT {
    MATCH (doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) = $ata
    WITH DISTINCT doc
    RETURN {hash: doc.hash, cnpjs: [(doc)-[:EMITIDO_POR]->(pj:PessoaJuridica) | pj.cnpj]} AS x
      ORDER BY x.hash
  } AS atas
"""


@dataclass(frozen=True)
class _Doc:
    hash: str
    tipo: str | None
    ano: int | None


@dataclass(frozen=True)
class _Fato:
    id: str
    natureza: str | None
    valor: Decimal
    mes: str | None
    cnpj: str | None
    pessoa: str | None
    de_fora: bool  # tem beneficiário, e nenhum é titular ou dependente do dossiê
    dependente: bool  # a renda é só de dependente
    do_ano: bool  # a data ou o ano do próprio fato é o do dossiê
    documentos: tuple[_Doc, ...]  # sem os de tipo rejeitado

    @property
    def ref(self) -> str:
        return f"FatoFiscal:{self.id}"

    @property
    def rotulo(self) -> str:
        n = SOMA.get(self.natureza or "")
        return n.rotulo if n else "rendimento"


def _decimal(bruto: Any) -> Decimal | None:
    if bruto is None or str(bruto) in ("", "null"):
        return None
    try:
        return Decimal(str(bruto))
    except InvalidOperation:
        return None


def _status_do_par(status: Sequence[str]) -> StatusGrafo1:
    """Do CONFRONTA e do TipoDocumento: rejeitado se um for; aprovado só se os dois forem."""
    if "rejeitado" in status:
        return "rejeitado"
    return "aprovado" if all(s == "aprovado" for s in status) else "proposto"


@dataclass(frozen=True)
class _Contexto:
    ano: int
    limite: Decimal
    vinculos: Mapping[str, StatusGrafo1]
    rejeitados: frozenset[str]
    atas: Mapping[str, tuple[str, ...]]  # CNPJ → hashes; vazio sem o tipo aprovado
    hashes_de_ata: frozenset[str]

    def status(self, tipo: str | None) -> StatusGrafo1:
        if tipo in self.rejeitados:
            return "rejeitado"
        return self.vinculos.get(tipo or "", "proposto")  # ausente conta como proposto

    def atas_de(self, f: _Fato) -> set[str]:
        proprias = {d.hash for d in f.documentos if d.hash in self.hashes_de_ata}
        return proprias | set(self.atas.get(f.cnpj or "", ()))

    def do_ano(self, f: _Fato) -> list[_Doc]:
        return [d for d in f.documentos if d.ano is None or d.ano == self.ano]


def _contexto(r: Mapping[str, Any], ano: int) -> _Contexto:
    atas: dict[str, tuple[str, ...]] = {}
    linhas = r["atas"] if r["ata_aprovada"] else []  # a dedução só com o tipo aprovado
    for ata in linhas:
        for cnpj in set(ata["cnpjs"]) - {None}:
            atas[cnpj] = (*atas.get(cnpj, ()), ata["hash"])
    return _Contexto(
        ano=ano,
        limite=_decimal(r["limite"]) or LIMITE_PADRAO,
        vinculos={x["tipo"]: _status_do_par(x["status"]) for x in r["tipos"]},
        rejeitados=frozenset(r["rejeitados"]),
        atas=atas,
        hashes_de_ata=frozenset(a["hash"] for a in linhas),
    )


def _fatos(r: Mapping[str, Any], ctx: _Contexto) -> list[_Fato]:
    saida = []
    for f in r["fatos"]:
        valor = _decimal(f["valor"])
        if valor is None or valor <= 0 or f["natureza"] in FORA | DEDUZIDOS:
            continue
        data = str(f["data"])[:7] if f["data"] else None
        mes = data or (str(f["periodo"])[:7] if f["periodo"] else None)
        anos = {str(f["ano"])} if f["ano"] is not None else set()
        anos |= {mes[:4]} if mes else set()
        if anos - {str(ctx.ano)}:
            continue  # o próprio fato é de outro ano-calendário
        validos = [x for x in f["documentos"] if ctx.status(x["tipo"]) != "rejeitado"]
        if f["documentos"] and not validos:
            continue  # sustentado só por tipo rejeitado: não soma nem é citado
        cnpjs = set(f["cnpjs"]) - {None}
        do_dossie = [p for p in f["pessoas"] if p["titular"] or p["dependente"]]
        pessoas = {p["id"] for p in do_dossie}
        saida.append(
            _Fato(
                id=f["id"],
                natureza=f["natureza"],
                valor=valor,
                mes=mes,
                cnpj=cnpjs.pop() if len(cnpjs) == 1 else None,
                pessoa=pessoas.pop() if len(pessoas) == 1 else None,
                de_fora=bool(f["pessoas"]) and not do_dossie,
                dependente=bool(do_dossie) and not any(p["titular"] for p in do_dossie),
                do_ano=bool(anos),
                documentos=tuple(_Doc(x["hash"], x["tipo"], x["ano"]) for x in validos),
            )
        )
    return saida


def _classe(f: _Fato, ctx: _Contexto) -> Classe:
    if f.natureza not in SOMA or f.de_fora:
        return "duvida"
    if f.natureza == LUCROS and ctx.atas_de(f):
        return "ata"
    fontes = ctx.do_ano(f)
    if not fontes:
        if f.documentos and not f.do_ano:
            return "duvida"  # só documento de outro ano, e o fato não diz o dele
        fontes = list(f.documentos)
    if not fontes:
        return "certa"  # veio da declaração: soma, e o suporte é cobrado
    aprovado = any(ctx.status(d.tipo) == "aprovado" for d in fontes)
    return "certa" if aprovado else "proposta"


def _repetidos(fatos: Sequence[_Fato], fixos: Set[str] = frozenset()) -> set[str]:
    """Os fatos cuja renda pode já estar em outro, da mesma natureza, empresa e beneficiário:

    - sem data e de mesmo valor: a segunda via do informe (fica o que tem documento);
    - o total do ano e os pagamentos datados da mesma empresa: o informe anual já inclui os
      pagamentos. Conta o maior dos dois lados; o outro fica em dúvida.

    ``fixos`` já contam e nunca saem: um fato a mais não enfraquece o que é certo."""
    anuais: dict[tuple[Any, ...], list[_Fato]] = defaultdict(list)
    datados: dict[tuple[Any, ...], list[_Fato]] = defaultdict(list)
    for f in sorted(fatos, key=lambda f: (f.id not in fixos, not f.documentos, f.id)):
        (datados if f.mes else anuais)[(f.natureza, f.cnpj, f.pessoa)].append(f)
    repetidos: set[str] = set()
    for chave, lista in anuais.items():
        unicos: dict[Decimal, _Fato] = {}
        for f in lista:
            if f.valor in unicos:
                repetidos.add(f.id)
            unicos.setdefault(f.valor, f)
        com_data = datados.get(chave, []) if f.cnpj else []  # sem empresa, não se relacionam
        lados = [list(unicos.values()), com_data] if com_data else []
        for lado in sorted(lados, key=lambda fs: (any(f.id in fixos for f in fs), _total(fs)))[:-1]:
            repetidos |= {f.id for f in lado}
    return repetidos


def _parcelas(fatos: Sequence[_Fato], ctx: _Contexto) -> dict[Classe, list[_Fato]]:
    classes = {f.id: _classe(f, ctx) for f in fatos}
    certas = [f for f in fatos if classes[f.id] == "certa"]
    repetidos = _repetidos(certas)
    fixos = {f.id for f in certas} - repetidos
    repetidos |= _repetidos(
        [f for f in fatos if f.id in fixos or classes[f.id] == "proposta"], fixos
    )
    parcelas: dict[Classe, list[_Fato]] = {"certa": [], "proposta": [], "duvida": [], "ata": []}
    for f in fatos:
        parcelas["duvida" if f.id in repetidos else classes[f.id]].append(f)
    return parcelas


def _total(fatos: Sequence[_Fato]) -> Decimal:
    return sum((f.valor for f in fatos), Decimal(0))


def _tipos(fatos: Sequence[_Fato], ctx: _Contexto, status: StatusGrafo1) -> set[str]:
    """Os tipos dos documentos do ano, com o status pedido, de onde os fatos saíram."""
    return {d.tipo for f in fatos for d in ctx.do_ano(f) if d.tipo and ctx.status(d.tipo) == status}


def _avaliar(r: Mapping[str, Any], dossie: str) -> list[Achado]:
    ano = r["ano"]
    if ano is None:
        return []  # sem ano-calendário não há "no ano" (e o motor não avalia a vigência)
    ctx = _contexto(r, ano)
    p = _parcelas(_fatos(r, ctx), ctx)
    certo, proposto, duvida = (_total(p[c]) for c in ("certa", "proposta", "duvida"))
    if certo + proposto + duvida <= ctx.limite:
        return []
    comum: dict[str, Any] = {"verificacao": "V15", "alvo": f"Dossie:{dossie}"}
    if certo + proposto <= ctx.limite:
        return [
            Achado(
                situacao="inconclusivo",
                motivo=MOTIVO_DUVIDA,
                explicacao=(
                    f"Soma dos rendimentos do ano: {reais(certo + proposto)}. Só passaria de"
                    f" {reais(ctx.limite)} com {reais(duvida)} que a soma não conta com certeza"
                    " (natureza que o art. 16-A só inclui em parte, documento de outro ano,"
                    " beneficiário de fora do dossiê ou renda que pode já estar em outro documento)."
                ),
                refs=tuple(f.ref for f in (*p["certa"], *p["proposta"], *p["duvida"])),
                **comum,
            )
        ]
    return [_acima(p, ctx, comum)]


def _acima(p: Mapping[Classe, list[_Fato]], ctx: _Contexto, comum: Mapping[str, Any]) -> Achado:
    """A soma passa do limite: só pela parcela certa ou com a de fonte proposta."""
    certa, proposta = p["certa"], p["proposta"]
    somados = [*certa, *proposta]
    depende = _total(certa) <= ctx.limite  # só passa com a parcela de fonte proposta
    faltam = {
        f.ref: tipos
        for f in certa
        if not ctx.do_ano(f)
        and (tipos := [t for t in SOMA[f.natureza or ""].suporte if ctx.status(t) == "aprovado"])
    }
    tipos_propostos = sorted(_tipos(proposta, ctx, "proposto"))
    citados = _tipos(certa, ctx, "aprovado") | {t for ts in faltam.values() for t in ts}

    partes = [
        f"Rendimentos acima de {reais(ctx.limite)}: sujeito à tributação mínima (art. 16-A), que a"
        " PoC não calcula; revisão humana.",
        f"Soma dos rendimentos do ano: {reais(_total(somados))}.",
    ]
    if de_dependentes := [f for f in somados if f.dependente]:
        partes.append(f"Inclui {reais(_total(de_dependentes))} de dependentes.")
    if faltam:
        lista = "; ".join(
            f"{f.rotulo}, {reais(f.valor)} ({' ou '.join(faltam[f.ref])})"
            for f in certa
            if f.ref in faltam
        )
        partes.append(f"Falta documento de suporte de: {lista}.")
    if proposta:
        sem_eles = (
            "o total só passa do limite com eles"
            if depende
            else f"sem eles, {reais(_total(certa))}, já acima do limite"
        )
        partes.append(
            f"Desse total, {reais(_total(proposta))} são de documento de tipo ainda proposto para a"
            f" V15 ({', '.join(tipos_propostos) or 'não classificado'}), que não é cobrado;"
            f" {sem_eles}."
        )
    documentos = {d.hash for f in somados for d in ctx.do_ano(f)}
    if p["ata"]:
        partes.append(
            f"Já sem {reais(_total(p['ata']))} de lucros com ata de lucros apurados até 2025."
        )
        citados.add(ATA)
        documentos |= {h for f in p["ata"] for h in ctx.atas_de(f)}
    if depende:
        citados |= set(tipos_propostos)
    return Achado(
        situacao="pendente" if faltam else ATENCAO,
        explicacao=" ".join(partes),
        documentos=tuple(f"Documento:{h}" for h in sorted(documentos)),
        refs=(
            *(f.ref for f in (*somados, *p["ata"])),
            *(f"TipoDocumento:{t}" for t in sorted(citados)),
        ),
        status_grafo1=("proposto",) if depende else (),
        vinculos=tuple(
            Vinculo(
                relacao="CONFRONTA",
                de="Verificacao:V15",
                para=f"TipoDocumento:{t}",
                status="proposto",
            )
            for t in tipos_propostos
        )
        if depende
        else (),
        **comum,
    )


@registrar
class V15:
    codigo: ClassVar[str] = "V15"
    versao: ClassVar[str] = "v15-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA, {"dossie": dossie, "ecac": "ecac", "ata": ATA}, timeout_s=10.0
        )
        if not linhas:
            return []  # V15 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        return _avaliar(linhas[0], dossie)


__all__ = [
    "AMBIGUOS",
    "CONSULTA",
    "DEDUZIDOS",
    "FORA",
    "MOTIVO_DUVIDA",
    "SOMA",
    "V15",
]
