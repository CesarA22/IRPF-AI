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
- **deduzidos:** o ganho de capital (inc. I) e, de 2026 a 2028, os lucros com ata de lucros
  apurados até 2025 emitida pela empresa que pagou (inc. XII; ``regras.lucros``, como na V14);
- **fora, porque não são rendimento:** ``FORA`` (DARF, doação efetuada, pagamento dedutível).

**Cada fato tem a certeza da fonte dele:**

- **certo:** saiu de documento de um tipo que a V15 CONFRONTA aprovado, ou não tem documento
  (veio da declaração), e o ano é o do dossiê: pela data ou pelo ano do próprio fato, ou pelo
  documento (do ano, ou sem ano);
- **de fonte proposta:** só de documento de tipo com CONFRONTA proposto ou ausente (as
  demonstrações da controlada). Entra na soma, mas não decide sozinho o destino do achado, e o
  documento não é cobrado;
- **em dúvida** (``DUVIDAS``): a natureza que o § 1º só inclui em parte (o isento do informe pode
  ser poupança ou LCI, incs. IV a VI; da doação recebida só o adiantamento da legítima ou da
  herança é deduzido, inc. III) ou que a soma não conhece, o documento só de outro ano, o
  beneficiário de fora do dossiê e a ata que não dá para conferir.

O fato sustentado só por documento de tipo REJEITADO não entra na soma nem é citado, como na
V14.

**A mesma renda não conta duas vezes** (``_piso``): a soma é a MENOR que os fatos permitem, e o
resto fica em dúvida. A segunda via do informe conta uma vez, e o total do ano já inclui os
pagamentos datados da mesma empresa. Por isso um fato a mais nunca enfraquece um achado, e os
ids não mudam o resultado.

**Um achado, no ``Dossie``** ("acima" é estrito):

- a soma dos fatos certos passa do limite: ``pendente`` quando algum deles não tem documento de
  suporte do ano (cobrado só o tipo aprovado), senão ``sinalizado`` (atenção humana, não
  pendência; ADR 0014). O texto diz quanto tem fonte proposta e que o limite já passa sem isso;
- só passa com os de fonte proposta: o mesmo achado, com os vínculos propostos, e o motor o
  deixa nos sinalizados até o consultor aprovar;
- só passa com o que está em dúvida: ``inconclusivo``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.verificador.contrato import (
    ATENCAO,
    Achado,
    LeitorGrafo,
    StatusGrafo1,
    Vinculo,
    registrar,
)
from irpf_ai.checks.verificador.regras.fontes import reais
from irpf_ai.checks.verificador.regras.lucros import (
    ATA,
    ATAS_DO_DOSSIE,
    CNPJS_DO_FATO,
    Atas,
    ano_do_fato,
    um_so,
)

INFORME_PJ = "TD-INFORME-RENDIMENTOS-PJ"
INFORME_FINANCEIRO = "TD-INFORME-FINANCEIRO"
EXTRATO_EXTERIOR = "TD-EXTRATO-EXTERIOR"
DEMONSTRACOES = "TD-DEMONSTRACOES-CONTROLADA"
LUCROS = "lucros_dividendos"
LIMITE_PADRAO = Decimal("600000")
ANOS_DA_ATA = range(2026, 2029)  # inc. XII, c, 1: pagamento de 2026 a 2028


@dataclass(frozen=True)
class _Natureza:
    rotulo: str
    suporte: tuple[str, ...]  # o que se cobra quando o fato não tem documento do ano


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

CERTO, PROPOSTO, COM_ATA, REPETIDO = "certo", "proposto", "com_ata", "repetido"
# Por que uma renda não conta com certeza (o texto vai na explicação).
DUVIDAS: dict[str, str] = {
    "natureza": "de natureza que o art. 16-A só inclui em parte ou que a soma não conhece",
    "ano": "só com documento de outro ano",
    "beneficiario": "de beneficiário de fora do dossiê",
    "ata": "com ata que não dá para conferir (a empresa dela ou a aprovação do tipo)",
    REPETIDO: "que pode já estar em outro documento da mesma fonte",
}
MOTIVO_DUVIDA = (
    "o total só passaria do limite com rendimento que a soma do art. 16-A não conta com certeza"
)

CONSULTA: LiteralString = (
    """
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
            cnpjs: """
    + CNPJS_DO_FATO
    + """,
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
  } AS fatos,"""
    + ATAS_DO_DOSSIE
)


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
    quando: str | None  # a data do pagamento (ou o mês); None: o total do ano
    cnpj: str | None
    pessoa: str | None
    de_fora: bool  # tem beneficiário, e nenhum é titular ou dependente do dossiê
    dependente: bool  # a renda é só de dependente
    do_ano: bool  # a data ou o ano do próprio fato é o do dossiê
    documentos: tuple[_Doc, ...]  # sem os de tipo rejeitado

    @property
    def ref(self) -> str:
        return f"FatoFiscal:{self.id}"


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


def _total(fatos: Iterable[_Fato]) -> Decimal:
    return sum((f.valor for f in fatos), Decimal(0))


@dataclass(frozen=True)
class _Contexto:
    ano: int
    limite: Decimal
    vinculos: Mapping[str, StatusGrafo1]
    rejeitados: frozenset[str]
    atas: Atas  # nenhuma fora de ``ANOS_DA_ATA`` ou com o tipo rejeitado
    ata_aprovada: bool

    def status(self, tipo: str | None) -> StatusGrafo1:
        if tipo in self.rejeitados:
            return "rejeitado"
        return self.vinculos.get(tipo or "", "proposto")  # ausente conta como proposto

    def do_ano(self, f: _Fato) -> list[_Doc]:
        """Os documentos que suportam o fato: do ano-calendário, ou sem ano."""
        return [d for d in f.documentos if d.ano is None or d.ano == self.ano]

    def sem_suporte(self, fatos: Iterable[_Fato]) -> Decimal:
        return _total(f for f in fatos if not self.do_ano(f))


def _contexto(r: Mapping[str, Any], ano: int) -> _Contexto:
    rejeitados = frozenset(r["rejeitados"])
    vale = ano in ANOS_DA_ATA and ATA not in rejeitados
    return _Contexto(
        ano=ano,
        limite=_decimal(r["limite"]) or LIMITE_PADRAO,
        vinculos={x["tipo"]: _status_do_par(x["status"]) for x in r["tipos"]},
        rejeitados=rejeitados,
        atas=Atas.ler(r["atas"] if vale else []),
        ata_aprovada=bool(r["ata_aprovada"]),
    )


def _fatos(r: Mapping[str, Any], ctx: _Contexto) -> list[_Fato]:
    saida = []
    for f in r["fatos"]:
        valor = _decimal(f["valor"])
        if valor is None or valor <= 0 or f["natureza"] in FORA | DEDUZIDOS:
            continue
        quando = str(f["data"] or f["periodo"] or "") or None
        ano = ano_do_fato(quando, f["ano"])
        if ano not in (None, str(ctx.ano)):
            continue  # o próprio fato é de outro ano-calendário
        validos = [x for x in f["documentos"] if ctx.status(x["tipo"]) != "rejeitado"]
        if f["documentos"] and not validos:
            continue  # sustentado só por tipo rejeitado: não soma nem é citado
        do_dossie = [p for p in f["pessoas"] if p["titular"] or p["dependente"]]
        saida.append(
            _Fato(
                id=f["id"],
                natureza=f["natureza"],
                valor=valor,
                quando=quando,
                cnpj=um_so(f["cnpjs"]),
                pessoa=um_so(p["id"] for p in do_dossie),
                de_fora=bool(f["pessoas"]) and not do_dossie,
                dependente=bool(do_dossie) and not any(p["titular"] for p in do_dossie),
                do_ano=ano is not None,
                documentos=tuple(_Doc(x["hash"], x["tipo"], x["ano"]) for x in validos),
            )
        )
    return saida


def _classe(f: _Fato, ctx: _Contexto) -> str:
    """``CERTO``, ``PROPOSTO``, ``COM_ATA`` ou a razão da dúvida (``DUVIDAS``)."""
    if f.natureza not in SOMA:
        return "natureza"
    if f.de_fora:
        return "beneficiario"
    if f.natureza == LUCROS:
        if ctx.atas.da_empresa(f.cnpj):
            return COM_ATA if ctx.ata_aprovada else "ata"
        if ctx.atas.sem_empresa(f.cnpj):
            return "ata"
    fontes = ctx.do_ano(f)
    if not fontes and f.documentos and not f.do_ano:
        return "ano"  # só documento de outro ano, e o fato não diz o dele
    fontes = fontes or list(f.documentos)
    if not fontes or any(ctx.status(d.tipo) == "aprovado" for d in fontes):
        return CERTO  # sem documento, veio da declaração: soma, e o suporte é cobrado
    return PROPOSTO


def _sem_repetir(mesma_fonte: Sequence[_Fato], ctx: _Contexto) -> list[_Fato]:
    """Fatos da mesma natureza, empresa e beneficiário, sem contar a mesma renda duas vezes:

    - mesmo valor e mesma data (ou os dois sem data): é a segunda via, e conta uma vez, pela que
      tem documento do ano;
    - o total do ano (sem data) já inclui os pagamentos datados: conta o maior dos dois lados."""
    vias: dict[tuple[str | None, Decimal], _Fato] = {}
    for f in sorted(mesma_fonte, key=lambda f: (not ctx.do_ano(f), not f.documentos, f.id)):
        vias.setdefault((f.quando, f.valor), f)
    lados = (
        [f for f in vias.values() if f.quando is None],
        [f for f in vias.values() if f.quando is not None],
    )
    return max(lados, key=lambda fs: (_total(fs), -ctx.sem_suporte(fs)))


def _piso(fatos: Iterable[_Fato], ctx: _Contexto) -> list[_Fato]:
    """Os fatos que contam na MENOR soma possível. O fato sem CNPJ pode ser de qualquer empresa
    conhecida da mesma natureza e beneficiário, ou de outra: vale a hipótese de menor total."""
    donos: dict[tuple[str, str], dict[str, list[_Fato]]] = defaultdict(lambda: defaultdict(list))
    for f in fatos:
        donos[(f.natureza or "", f.pessoa or "")][f.cnpj or ""].append(f)
    contam: list[_Fato] = []
    for _, empresas in sorted(donos.items()):
        sem_cnpj = empresas.pop("", [])
        conhecidas = [e for _, e in sorted(empresas.items())]
        hipoteses = [[*conhecidas, sem_cnpj]]
        if sem_cnpj:
            hipoteses += [
                [*conhecidas[:i], [*e, *sem_cnpj], *conhecidas[i + 1 :]]
                for i, e in enumerate(conhecidas)
            ]
        somas = [[f for fonte in h for f in _sem_repetir(fonte, ctx)] for h in hipoteses]
        contam += min(somas, key=lambda fs: (_total(fs), ctx.sem_suporte(fs)))
    return sorted(contam, key=lambda f: f.id)


def _avaliar(r: Mapping[str, Any], dossie: str) -> list[Achado]:
    ano = r["ano"]
    if ano is None:
        return []  # sem ano-calendário não há "no ano" (e o motor não avalia a vigência)
    ctx = _contexto(r, ano)
    classes: dict[str, list[_Fato]] = defaultdict(list)
    for f in _fatos(r, ctx):
        classes[_classe(f, ctx)].append(f)
    candidatos = [*classes[CERTO], *classes[PROPOSTO]]
    certos, somados = _piso(classes[CERTO], ctx), _piso(candidatos, ctx)
    contam = {f.id for f in somados}
    classes[REPETIDO] = [f for f in candidatos if f.id not in contam]
    duvidas = {razao: classes[razao] for razao in DUVIDAS if classes[razao]}
    if _total(somados) > ctx.limite:
        return [_acima(certos, somados, classes[COM_ATA], duvidas, ctx, dossie)]
    em_duvida = [f for fs in duvidas.values() for f in fs]
    if _total(somados) + _total(em_duvida) <= ctx.limite:
        return []
    return [
        Achado(
            verificacao="V15",
            alvo=f"Dossie:{dossie}",
            situacao="inconclusivo",
            motivo=MOTIVO_DUVIDA,
            explicacao=(
                f"Soma dos rendimentos do ano: {reais(_total(somados))}. Só passaria de"
                f" {reais(ctx.limite)} com renda que não conta com certeza: {_texto(duvidas)}."
            ),
            documentos=_documentos(
                [d.hash for f in (*somados, *em_duvida) for d in f.documentos]
                + [h for f in classes["ata"] for h in ctx.atas.possiveis(f.cnpj)]
            ),
            refs=tuple(f.ref for f in (*somados, *em_duvida)),
        )
    ]


def _texto(duvidas: Mapping[str, Sequence[_Fato]]) -> str:
    return "; ".join(f"{reais(_total(fs))} {DUVIDAS[razao]}" for razao, fs in duvidas.items())


def _documentos(hashes: Iterable[str]) -> tuple[str, ...]:
    return tuple(f"Documento:{h}" for h in sorted(set(hashes)))


def _acima(
    certos: Sequence[_Fato],
    somados: Sequence[_Fato],
    com_ata: Sequence[_Fato],
    duvidas: Mapping[str, Sequence[_Fato]],
    ctx: _Contexto,
    dossie: str,
) -> Achado:
    """A soma passa do limite: só com os fatos certos, ou também com os de fonte proposta."""
    depende = _total(certos) <= ctx.limite  # só passa com os de fonte proposta
    faltam = {
        f.id: tipos
        for f in certos
        if not ctx.do_ano(f)
        and (tipos := [t for t in SOMA[f.natureza or ""].suporte if ctx.status(t) == "aprovado"])
    }
    tipos_dos_certos = {d.tipo for f in certos for d in ctx.do_ano(f) if d.tipo}
    citados = {t for t in tipos_dos_certos if ctx.status(t) == "aprovado"}
    citados |= {t for tipos in faltam.values() for t in tipos}
    propostos = sorted(
        {
            d.tipo
            for f in somados
            if _classe(f, ctx) == PROPOSTO
            for d in f.documentos
            if d.tipo and ctx.status(d.tipo) == "proposto"
        }
    )
    partes = [
        f"Rendimentos acima de {reais(ctx.limite)}: sujeito à tributação mínima (art. 16-A), que a"
        " PoC não calcula; revisão humana.",
    ]
    if faltam:
        lista = sorted(
            f"{SOMA[f.natureza or ''].rotulo}, {reais(f.valor)} ({' ou '.join(faltam[f.id])})"
            for f in certos
            if f.id in faltam
        )
        partes.append(f"Falta documento de suporte de: {'; '.join(lista)}.")
    partes.append(f"Soma dos rendimentos do ano: {reais(_total(somados))}.")
    if de_dependentes := [f for f in somados if f.dependente]:
        partes.append(f"Inclui {reais(_total(de_dependentes))} de dependentes.")
    if a_mais := _total(somados) - _total(certos):
        sem_eles = (
            "o total só passa do limite com eles"
            if depende
            else f"sem eles, {reais(_total(certos))}, já acima do limite"
        )
        partes.append(
            f"Desse total, {reais(a_mais)} são de documento de tipo ainda proposto para a V15"
            f" ({', '.join(propostos) or 'não classificado'}), que não é cobrado; {sem_eles}."
        )
    if com_ata:  # a mesma renda em mais de um documento é deduzida uma vez, e todos são citados
        deduzido = _total(_piso(com_ata, ctx))
        partes.append(f"Já sem {reais(deduzido)} de lucros com ata de lucros apurados até 2025.")
        citados.add(ATA)
    if duvidas:
        partes.append(f"Fora da soma, por não contar com certeza: {_texto(duvidas)}.")
    if depende:
        citados |= set(propostos)
    hashes = [d.hash for f in (*certos, *somados) for d in ctx.do_ano(f)]
    hashes += [d.hash for f in com_ata for d in f.documentos]
    hashes += [h for f in com_ata for h in ctx.atas.da_empresa(f.cnpj)]
    refs = [f.ref for f in (*certos, *somados, *com_ata)]
    refs += [f.ref for fs in duvidas.values() for f in fs]
    return Achado(
        verificacao="V15",
        alvo=f"Dossie:{dossie}",
        situacao="pendente" if faltam else ATENCAO,
        explicacao=" ".join(partes),
        documentos=_documentos(hashes),
        refs=(*dict.fromkeys(refs), *(f"TipoDocumento:{t}" for t in sorted(citados))),
        status_grafo1=("proposto",) if depende else (),
        vinculos=tuple(
            Vinculo(
                relacao="CONFRONTA",
                de="Verificacao:V15",
                para=f"TipoDocumento:{t}",
                status="proposto",
            )
            for t in propostos
        )
        if depende
        else (),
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
    "DUVIDAS",
    "FORA",
    "MOTIVO_DUVIDA",
    "SOMA",
    "V15",
]
