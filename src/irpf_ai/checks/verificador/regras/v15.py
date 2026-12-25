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
  beneficiário de fora do dossiê ou não identificado e a ata que não dá para conferir.

O fato sustentado só por documento de tipo REJEITADO não entra na soma nem é citado, como na
V14.

**A mesma renda não conta duas vezes.** Ela aparece na declaração e nos documentos, às vezes em
mais de um e com valores diferentes (segunda via, informe retificado, divergência que é da V08).
A soma é um PISO, por natureza e beneficiário (``_piso``): só o que certamente são rendas
diferentes. O resto fica em dúvida. São rendas diferentes:

- as linhas da mesma leitura (cada documento, e a declaração, é uma **leitura**);
- as de empresas conhecidas diferentes, e as de datas diferentes. Mas o total do ano já inclui os
  pagamentos datados;
- a única presunção: onde a fonte nunca tem CNPJ (exterior, pessoa física), as de documentos com
  valores diferentes, que são de fontes diferentes.

Já a renda sem CNPJ pode ser a de qualquer empresa. Um fato a mais nunca enfraquece um achado, e
os ids não mudam o resultado.

**Um achado, no ``Dossie``** ("acima" é estrito):

- a soma dos fatos certos passa do limite: ``pendente`` quando ela tem renda que nenhum documento
  do ano pode comprovar (``_falta``), senão ``sinalizado`` (atenção humana, não pendência; ADR
  0014). Cada documento vale para uma linha declarada sem documento, e a diferença de valor
  entre os dois é divergência, não falta. Só se cobra o tipo aprovado. O texto diz quanto tem
  fonte proposta e que o limite já passa sem isso;
- só passa com os de fonte proposta: o mesmo achado, com os vínculos propostos, e o motor o
  deixa nos sinalizados até o consultor aprovar;
- só passa com o que está em dúvida: ``inconclusivo``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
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
TOLERANCIA = Decimal("0.01")
DECLARACAO = "declaração"  # a leitura dos fatos sem documento
ANOS_DA_ATA = range(2026, 2029)  # inc. XII, c, 1: pagamento de 2026 a 2028


@dataclass(frozen=True)
class _Natureza:
    rotulo: str
    suporte: tuple[str, ...]  # o que se cobra quando a renda não tem documento do ano
    sem_cnpj: bool = False  # a fonte é do exterior ou pessoa física: nunca tem CNPJ


SOMA: dict[str, _Natureza] = {
    "rendimento_tributavel_pj": _Natureza("rendimento tributável de PJ", (INFORME_PJ,)),
    "rendimento_exclusivo_pj": _Natureza("rendimento exclusivo de PJ", (INFORME_PJ,)),
    "rendimento_exclusivo": _Natureza("rendimento exclusivo", (INFORME_FINANCEIRO,)),
    LUCROS: _Natureza("lucros e dividendos", (INFORME_PJ, INFORME_FINANCEIRO)),
    "aplicacao_exterior_14754": _Natureza(
        "aplicação no exterior", (EXTRATO_EXTERIOR,), sem_cnpj=True
    ),
    "rendimento_tributavel_pf_exterior": _Natureza(
        "rendimento de pessoa física ou do exterior", (EXTRATO_EXTERIOR,), sem_cnpj=True
    ),
    "lucro_controlada_exterior": _Natureza(
        "lucro de controlada no exterior", (DEMONSTRACOES,), sem_cnpj=True
    ),
}
DEDUZIDOS = frozenset({"ganho_capital"})
AMBIGUOS = frozenset({"rendimento_isento", "doacao_recebida"})
FORA = frozenset({"imposto_pago_darf", "doacao_efetuada", "pagamento_dedutivel"})

CERTO, PROPOSTO, COM_ATA, REPETIDO = "certo", "proposto", "com_ata", "repetido"
# Por que uma renda não conta com certeza (o texto vai na explicação).
DUVIDAS: dict[str, str] = {
    "natureza": "de natureza que o art. 16-A só inclui em parte ou que a soma não conhece",
    "ano": "só com documento de outro ano",
    "beneficiario": "de beneficiário de fora do dossiê ou não identificado",
    "ata": "com ata que não dá para conferir (a empresa dela ou a aprovação do tipo)",
    REPETIDO: "que pode ser a mesma já somada, lida em outro lugar",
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
            // o BENEFICIARIO do fato; sem ele, em nome de quem está o documento (como na V01)
            pessoas: CASE WHEN EXISTS { (f)-[:BENEFICIARIO]->(:PessoaFisica) }
              THEN [(f)-[:BENEFICIARIO]->(p:PessoaFisica)
                    | {id: p.id_pseudonimo, titular: EXISTS { (p)-[:TITULAR_DE]->(d) },
                       dependente: EXISTS { (p)-[:DEPENDENTE_EM]->(d) }}]
              ELSE [(f)-[:EXTRAIDO_DE]->(:Documento)-[:EM_NOME_DE]->(p:PessoaFisica)
                    | {id: p.id_pseudonimo, titular: EXISTS { (p)-[:TITULAR_DE]->(d) },
                       dependente: EXISTS { (p)-[:DEPENDENTE_EM]->(d) }}] END,
            documentos: COLLECT {
              MATCH (f)-[:EXTRAIDO_DE]->(doc:Documento)-[:INTEGRA]->(d)
              WITH DISTINCT doc
              RETURN {hash: doc.hash, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido),
                      ano: doc.ano_calendario} AS x ORDER BY x.hash
            }} AS fato ORDER BY fato.id
  } AS fatos,"""
    + ATAS_DO_DOSSIE
)


type _Dono = tuple[str, str]  # (natureza, beneficiário)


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
    pessoa: str | None  # titular ou dependente do dossiê; None: de fora ou não identificado
    dependente: bool  # a renda é só de dependente
    do_ano: bool  # a data ou o ano do próprio fato é o do dossiê
    documentos: tuple[_Doc, ...]  # sem os de tipo rejeitado

    @property
    def ref(self) -> str:
        return f"FatoFiscal:{self.id}"

    @property
    def dono(self) -> _Dono:
        return self.natureza or "", self.pessoa or ""

    @property
    def fonte(self) -> str | Decimal | None:
        """Quem pagou: o CNPJ. Onde a fonte nunca tem CNPJ, o valor é que separa os documentos."""
        if self.cnpj is None and self.documentos and SOMA[self.natureza or ""].sem_cnpj:
            return self.valor
        return self.cnpj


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


def _soma(valores: Iterable[Decimal]) -> Decimal:
    return sum(valores, Decimal(0))


def _total(fatos: Iterable[_Fato]) -> Decimal:
    return _soma(f.valor for f in fatos)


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

    def cobrados(self, natureza: str) -> list[str]:
        """Os tipos que suportam a natureza e a V15 já pode cobrar: os aprovados."""
        return [t for t in SOMA[natureza].suporte if self.status(t) == "aprovado"]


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
        quando = str(f["data"] or f["periodo"] or "")[:10] or None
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
    if f.pessoa is None:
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


def _grupos[K](fatos: Iterable[_Fato], chave: Callable[[_Fato], K]) -> dict[K, list[_Fato]]:
    grupos: dict[K, list[_Fato]] = defaultdict(list)
    for f in fatos:
        grupos[chave(f)].append(f)
    return grupos


def _numa_data(fatos: Iterable[_Fato]) -> Decimal:
    """O que se recebeu numa data (ou no total do ano), pelo menos: a maior leitura de cada fonte
    conhecida, somadas, ou uma leitura inteira (com o que não traz o CNPJ), se ela for maior."""
    leituras: dict[str, Decimal] = defaultdict(Decimal)
    fontes: dict[str | Decimal, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for f in fatos:
        for leitura in {d.hash for d in f.documentos} or {DECLARACAO}:
            leituras[leitura] += f.valor
            if f.fonte is not None:
                fontes[f.fonte][leitura] += f.valor
    return max(_soma(max(da_fonte.values()) for da_fonte in fontes.values()), *leituras.values())


def _no_ano(fatos: Iterable[_Fato]) -> Decimal:
    """O que se recebeu no ano, pelo menos. Datas diferentes somam; o total de um mês
    (``AAAA-MM``) já inclui os dias dele, e o total do ano, todos os pagamentos datados."""
    datas = {q: _numa_data(fs) for q, fs in _grupos(fatos, lambda f: f.quando or "").items()}
    do_ano = datas.pop("", Decimal(0))
    meses: dict[str, Decimal] = defaultdict(Decimal)
    for quando in sorted(datas, key=len, reverse=True):  # os dias, e só depois o mês inteiro
        mes, valor = quando[:7], datas[quando]
        meses[mes] = max(meses[mes], valor) if quando == mes else meses[mes] + valor
    return max(do_ano, _soma(meses.values()))


def _piso(fatos: Iterable[_Fato]) -> Decimal:
    """A soma certa de uma natureza e de um beneficiário: empresa por empresa ou tudo junto (com o
    que não tem CNPJ). As duas contas são pisos, e vale a maior."""
    fatos = list(fatos)
    empresas = _grupos((f for f in fatos if f.cnpj), lambda f: f.cnpj)
    return max(_soma(map(_no_ano, empresas.values())), _no_ano(fatos))


def _por_dono(fatos: Iterable[_Fato]) -> dict[_Dono, Decimal]:
    return {dono: _piso(fs) for dono, fs in _grupos(fatos, lambda f: f.dono).items()}


def _conciliados(fatos: Iterable[_Fato], ctx: _Contexto) -> list[_Fato]:
    """Para a cobrança, cada documento do ano vale para uma linha sem documento, a de valor mais
    próximo: da mesma data (ou do total do ano) e da mesma empresa, ou de qualquer uma se um dos
    dois não traz o CNPJ. A linha fica no máximo com o valor dele: a diferença é divergência, e
    não falta de documento. A segunda via (mesma fonte, data e valor) só vale para outra linha
    igual."""
    linhas: dict[int, _Fato] = {}
    documentos: dict[int, _Fato] = {}
    vias: set[int] = set()
    vistos: set[tuple[object, ...]] = set()
    for n, f in enumerate(fatos):
        if not ctx.do_ano(f):
            linhas[n] = f
            continue
        documentos[n] = f
        if (chave := (f.fonte, f.quando, f.valor)) in vistos and f.fonte is not None:
            vias.add(n)
        vistos.add(chave)
    pares = sorted(
        (
            # primeiro a empresa conhecida dos dois lados; a linha sem CNPJ fica com o que sobrar
            2 if linha.cnpj is None else int(doc.cnpj is None),
            abs(linha.valor - doc.valor),
            d in vias,
            *(linha.valor, linha.cnpj or "", doc.valor, doc.cnpj or ""),  # nunca pela ordem dos ids
            *(n, d),
        )
        for n, linha in linhas.items()
        for d, doc in documentos.items()
        if linha.quando == doc.quando
        and (linha.cnpj == doc.cnpj or None in (linha.cnpj, doc.cnpj))
        and (linha.valor == doc.valor or d not in vias)
    )
    saida = []
    for *_, n, d in pares:
        if n in linhas and d in documentos:
            linha, doc = linhas.pop(n), documentos.pop(d)
            saida += [doc, replace(linha, valor=min(linha.valor, doc.valor))]
    return [*saida, *linhas.values(), *(f for d, f in documentos.items() if d not in vias)]


def _falta(fatos: Iterable[_Fato], ctx: _Contexto) -> Decimal:
    """Da soma certa, o que nenhum documento do ano pode comprovar: as duas contas do ``_piso``,
    menos tudo o que os documentos somam. O documento sem CNPJ pode ser de qualquer empresa."""
    fatos = _conciliados(fatos, ctx)
    empresas = _grupos(fatos, lambda f: f.cnpj)
    sem_cnpj = _total(f for f in empresas.pop(None, []) if ctx.do_ano(f))
    comprovam = {
        cnpj: max(  # o total do ano já inclui os pagamentos datados
            _total(f for f in fs if ctx.do_ano(f) and f.quando is None),
            _total(f for f in fs if ctx.do_ano(f) and f.quando),
        )
        for cnpj, fs in empresas.items()
    }
    por_empresa = _soma(max(Decimal(0), _no_ano(fs) - comprovam[c]) for c, fs in empresas.items())
    return max(por_empresa, _no_ano(fatos) - _soma(comprovam.values())) - sem_cnpj


def _cobrancas(certos: Iterable[_Fato], ctx: _Contexto) -> list[tuple[str, Decimal]]:
    """A natureza e o valor sem documento, por beneficiário, do que a V15 já pode cobrar. Um
    centavo de arredondamento por valor somado não é falta."""
    donos = _grupos(certos, lambda f: f.dono)
    faltas = [(natureza, _falta(fs, ctx), len(fs)) for (natureza, _), fs in donos.items()]
    return sorted(
        (n, v) for n, v, valores in faltas if v > TOLERANCIA * valores and ctx.cobrados(n)
    )


def _avaliar(r: Mapping[str, Any], dossie: str) -> list[Achado]:
    ano = r["ano"]
    if ano is None:
        return []  # sem ano-calendário não há "no ano" (e o motor não avalia a vigência)
    ctx = _contexto(r, ano)
    classes: dict[str, list[_Fato]] = defaultdict(list)
    for f in _fatos(r, ctx):
        classes[_classe(f, ctx)].append(f)
    somaveis = [*classes[CERTO], *classes[PROPOSTO]]
    soma = _por_dono(somaveis)
    total = _soma(soma.values())
    duvidas = {razao: _total(classes[razao]) for razao in DUVIDAS if classes[razao]}
    if (repetido := _total(somaveis) - total) > 0:
        duvidas[REPETIDO] = repetido
    if total > ctx.limite:
        return [_acima(classes, soma, duvidas, ctx, dossie)]
    if total + _soma(duvidas.values()) <= ctx.limite:
        return []
    citados = [*somaveis, *(f for razao in DUVIDAS for f in classes[razao])]
    return [
        Achado(
            verificacao="V15",
            alvo=f"Dossie:{dossie}",
            situacao="inconclusivo",
            motivo=MOTIVO_DUVIDA,
            explicacao=(
                f"Soma dos rendimentos do ano: {reais(total)}. Só passaria de"
                f" {reais(ctx.limite)} com renda que não conta com certeza: {_texto(duvidas)}."
            ),
            documentos=_documentos(
                [d.hash for f in citados for d in f.documentos]
                + [h for f in classes["ata"] for h in ctx.atas.possiveis(f.cnpj)]
            ),
            refs=_refs(citados),
        )
    ]


def _texto(duvidas: Mapping[str, Decimal]) -> str:
    return "; ".join(f"{reais(valor)} {DUVIDAS[razao]}" for razao, valor in duvidas.items())


def _refs(fatos: Iterable[_Fato]) -> tuple[str, ...]:
    return tuple(sorted({f.ref for f in fatos}))


def _documentos(hashes: Iterable[str]) -> tuple[str, ...]:
    return tuple(f"Documento:{h}" for h in sorted(set(hashes)))


def _acima(
    classes: Mapping[str, Sequence[_Fato]],
    soma: Mapping[_Dono, Decimal],
    duvidas: Mapping[str, Decimal],
    ctx: _Contexto,
    dossie: str,
) -> Achado:
    """``soma`` passa do limite: só com os fatos certos, ou também com os de fonte proposta."""
    somaveis, com_ata = [*classes[CERTO], *classes[PROPOSTO]], classes[COM_ATA]
    certa = _por_dono(classes[CERTO])
    total, total_certo = _soma(soma.values()), _soma(certa.values())
    depende = total_certo <= ctx.limite  # só passa com os de fonte proposta
    faltas = _cobrancas(classes[CERTO], ctx)
    citados = {
        d.tipo
        for f in classes[CERTO]
        for d in ctx.do_ano(f)
        if d.tipo and ctx.status(d.tipo) == "aprovado"
    }
    citados |= {t for natureza, _ in faltas for t in ctx.cobrados(natureza)}
    propostos = sorted(
        {
            d.tipo
            for f in classes[PROPOSTO]
            if soma[f.dono] > certa.get(f.dono, Decimal(0))  # é ele que aumenta a soma
            for d in f.documentos
            if d.tipo and ctx.status(d.tipo) == "proposto"
        }
    )
    partes = [
        f"Rendimentos acima de {reais(ctx.limite)}: sujeito à tributação mínima (art. 16-A), que a"
        " PoC não calcula; revisão humana.",
    ]
    if faltas:
        lista = "; ".join(
            f"{SOMA[n].rotulo}, {reais(v)} ({' ou '.join(ctx.cobrados(n))})" for n, v in faltas
        )
        partes.append(f"Falta documento de suporte de: {lista}.")
    partes.append(f"Soma dos rendimentos do ano: {reais(total)}.")
    if de_dependentes := {f.dono for f in somaveis if f.dependente}:
        partes.append(f"Inclui {reais(_soma(soma[d] for d in de_dependentes))} de dependentes.")
    if a_mais := total - total_certo:
        sem_eles = (
            "o total só passa do limite com eles"
            if depende
            else f"sem eles, {reais(total_certo)}, já acima do limite"
        )
        partes.append(
            f"Desse total, {reais(a_mais)} são de documento de tipo ainda proposto para a V15"
            f" ({', '.join(propostos) or 'não classificado'}), que não é cobrado; {sem_eles}."
        )
    if com_ata:  # a mesma renda em mais de um documento é deduzida uma vez, e todos são citados
        deduzido = _soma(_por_dono(com_ata).values())
        partes.append(f"Já sem {reais(deduzido)} de lucros com ata de lucros apurados até 2025.")
        citados.add(ATA)
    if duvidas:
        partes.append(f"Fora da soma, por não contar com certeza: {_texto(duvidas)}.")
    if depende:
        citados |= set(propostos)
    hashes = [d.hash for f in somaveis for d in ctx.do_ano(f)]
    hashes += [d.hash for f in com_ata for d in f.documentos]
    hashes += [h for f in com_ata for h in ctx.atas.da_empresa(f.cnpj)]
    refs = _refs([*somaveis, *com_ata, *(f for razao in DUVIDAS for f in classes[razao])])
    return Achado(
        verificacao="V15",
        alvo=f"Dossie:{dossie}",
        situacao="pendente" if faltas else ATENCAO,
        explicacao=" ".join(partes),
        documentos=_documentos(hashes),
        refs=(*refs, *(f"TipoDocumento:{t}" for t in sorted(citados))),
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
