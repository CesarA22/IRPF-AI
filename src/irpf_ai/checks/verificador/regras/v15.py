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
  0014). Só se cobra o tipo aprovado. O texto diz quanto tem fonte proposta e que o limite já
  passa sem isso;
- só passa com os de fonte proposta: o mesmo achado, com os vínculos propostos, e o motor o
  deixa nos sinalizados até o consultor aprovar;
- só passa com o que está em dúvida: ``inconclusivo``.

**O que se cobra** (``_falta``) também é um piso: se cada renda tem o seu documento, nada.

- Um documento do ano comprova linhas inteiras, uma ou várias (o informe com o total da empresa),
  com a data dele ou com as que ela inclui: as de soma mais próxima do valor. A diferença é
  divergência (da V08), e não falta; a sobra não comprova outra linha.
- O informe já inclui os recibos da empresa: só o resto dele comprova outro pagamento.
- No total declarado do ano ou do mês, os recibos das datas que ele inclui contam pelo valor.
- Duas leituras do mesmo comprovante (mesma fonte e data, e valor até 10% diferente: a segunda
  via, o informe retificado) contam uma vez. São de rendas diferentes se há, na data delas, uma
  linha parecida com a segunda e, para a primeira, outra ou várias que somam um valor parecido; ou
  se há linhas que somam exatamente o valor da segunda, se é outro, e as demais também batem ao
  centavo com os documentos delas.
- O fato sem CNPJ lido pode ser de qualquer empresa, mas de uma só, e não é segunda leitura do que
  tem CNPJ. Vale a divisão em que menos renda fica sem documento de valor igual e, no empate, de
  valor parecido.
- Com divisões demais para comparar (``MAX_DIVISOES``), saem da conta a cópia de um documento e a
  empresa em dia; se há linha sem CNPJ, ela fica com uma linha para cada documento (``_totais``).
  Se ainda são demais, cada empresa se confere sozinha, com a mesma conta se couber e, senão, pelo
  valor; o documento sem CNPJ vale na data dele e só para uma empresa (``_ao_menos``).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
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
PARECIDO = Decimal("0.9")  # duas leituras do mesmo comprovante diferem em até 10%
MAX_DIVISOES = 100_000  # até quantas se comparam; acima disso, vale ``_ao_menos``
ZERO = Decimal(0)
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
    def data(self) -> str:
        """``quando``, com o total do ano em ``""``: cada data começa pelas que a incluem."""
        return self.quando or ""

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


def _ano(datas: Mapping[str, Decimal]) -> Decimal:
    """O total do ano, do valor de cada data. Datas diferentes somam; o total de um mês
    (``AAAA-MM``) já inclui os dias dele, e o do ano (``""``), todos os pagamentos datados."""
    meses: dict[str, Decimal] = defaultdict(Decimal)
    for quando in sorted(filter(None, datas), key=len, reverse=True):  # os dias, e só depois o mês
        mes, valor = quando[:7], datas[quando]
        meses[mes] = max(meses[mes], valor) if quando == mes else meses[mes] + valor
    return max(datas.get("", Decimal(0)), _soma(meses.values()))


def _por_data(fatos: Iterable[_Fato]) -> dict[str, list[_Fato]]:
    return _grupos(fatos, lambda f: f.quando or "")


def _no_ano(fatos: Iterable[_Fato]) -> Decimal:
    """O que se recebeu no ano, pelo menos."""
    return _ano({quando: _numa_data(fs) for quando, fs in _por_data(fatos).items()})


def _piso(fatos: Iterable[_Fato]) -> Decimal:
    """A soma certa de uma natureza e de um beneficiário: empresa por empresa ou tudo junto (com o
    que não tem CNPJ). As duas contas são pisos, e vale a maior."""
    fatos = list(fatos)
    empresas = _grupos((f for f in fatos if f.cnpj), lambda f: f.cnpj)
    return max(_soma(map(_no_ano, empresas.values())), _no_ano(fatos))


def _por_dono(fatos: Iterable[_Fato]) -> dict[_Dono, Decimal]:
    return {dono: _piso(fs) for dono, fs in _grupos(fatos, lambda f: f.dono).items()}


def _parecidos(a: Decimal, b: Decimal) -> bool:
    return min(a, b) >= PARECIDO * max(a, b)


type _Valores = tuple[Decimal, ...]  # do maior para o menor
type _Prova = Callable[[_Valores, _Valores], _Valores]  # dos documentos e das linhas, as que sobram


def _valores(valores: Iterable[Decimal]) -> _Valores:
    return tuple(sorted(valores, reverse=True))


def _partes(conjunto: int) -> Iterator[int]:
    """Os subconjuntos não vazios de um conjunto (um bit para cada elemento)."""
    parte = conjunto
    while parte:
        yield parte
        parte = (parte - 1) & conjunto


def _somas(linhas: Iterable[Decimal]) -> list[Decimal]:
    """A soma de cada conjunto de linhas."""
    somas = [ZERO]
    for v in linhas:
        somas += [s + v for s in somas]
    return somas


def _sobram(linhas: _Valores, usadas: int) -> _Valores:
    return tuple(v for n, v in enumerate(linhas) if not usadas >> n & 1)


def _maximo(docs: _Valores, linhas: _Valores, serve: Callable[[Decimal, Decimal], bool]) -> int:
    """As linhas que os documentos comprovam, no máximo, se cada um vale para um conjunto delas
    cuja soma ``serve``."""
    if not docs:
        return 0
    somas = _somas(linhas)
    comprovadas = {0}
    for doc in docs:
        comprovadas |= {
            usadas | grupo
            for usadas in comprovadas
            for grupo in _partes(len(somas) - 1 ^ usadas)
            if serve(somas[grupo], doc)
        }
    return max(comprovadas, key=somas.__getitem__)


def _com_valor_igual(docs: _Valores, linhas: _Valores) -> _Valores:
    centavos = TOLERANCIA * len(linhas)
    return _sobram(linhas, _maximo(docs, linhas, lambda soma, doc: abs(soma - doc) <= centavos))


def _com_valor_parecido(docs: _Valores, linhas: _Valores) -> _Valores:
    return _sobram(linhas, _maximo(docs, linhas, lambda soma, doc: PARECIDO * soma <= doc))


def _com_o_mais_proximo(docs: _Valores, linhas: _Valores) -> _Valores:
    """Cada documento comprova uma linha ou mais, na divisão de menor diferença total. Com tantos
    documentos quanto linhas, cada linha tem o seu."""
    if len(docs) >= len(linhas):
        return ()
    if not docs:
        return linhas
    somas = _somas(linhas)
    divisoes = {0: ZERO}  # as linhas comprovadas: a menor diferença
    for doc in docs:
        proximas: dict[int, Decimal] = {}
        for usadas, diferenca in divisoes.items():
            for grupo in _partes(len(somas) - 1 ^ usadas):
                nova = diferenca + abs(doc - somas[grupo])
                proximas[usadas | grupo] = min(nova, proximas.get(usadas | grupo, nova))
        divisoes = proximas
    return _sobram(linhas, min(divisoes, key=lambda u: (divisoes[u], -somas[u], u)))


def _por_valor(docs: _Valores, linhas: _Valores) -> _Valores:
    """Os documentos, juntos, contam pelo valor."""
    return _menos(linhas, _soma(docs)) if _e_falta(_soma(linhas) - _soma(docs), linhas) else ()


def _e_falta(resto: Decimal, linhas: Iterable[Decimal]) -> bool:
    """O que resta das linhas, contadas pelo valor, é divergência se está mais perto de nada do que
    da menor delas, ou no meio: como na conta exata, no empate o documento comprova mais."""
    return resto > min(filter(None, linhas), default=ZERO) / 2


def _menos(linhas: _Valores, valor: Decimal) -> _Valores:
    """As linhas, menos um valor que não é de nenhuma em especial: sai das menores."""
    sobram: list[Decimal] = []
    for v in reversed(linhas):
        sobram.append(max(ZERO, v - valor))
        valor = max(ZERO, valor - v)
    return _valores(filter(None, sobram))


def _conciliados(
    fatos: Iterable[_Fato], ctx: _Contexto, prova: _Prova
) -> tuple[list[tuple[_Fato, _Fato | None]], list[_Fato], list[_Fato]]:
    """As linhas, cada uma com o documento de valor mais próximo, da mesma data e empresa (ou de
    qualquer uma, se um dos dois não traz o CNPJ); os documentos; e as segundas leituras deles, da
    mesma fonte e data, com valor até 10% diferente. A que tem uma linha parecida só para ela é o
    documento de outra renda, se a primeira também tem a sua, ou várias de soma parecida: senão, a
    primeira ficaria livre para comprovar qualquer renda. ``_por_valor`` conta as duas."""
    ordem = sorted(fatos, key=lambda f: (-f.valor, f.cnpj or "", f.quando or ""))
    linhas = [f for f in ordem if not ctx.do_ano(f)]
    docs = [f for f in ordem if ctx.do_ano(f)]
    primeira: dict[int, int] = {}  # da leitura repetida: a primeira, de maior valor
    maior: dict[tuple[object, ...], int] = {}
    for d, doc in enumerate(docs):
        p = maior.setdefault((doc.fonte, doc.quando), d)
        if p != d and doc.fonte is not None and _parecidos(doc.valor, docs[p].valor):
            primeira[d] = p
        else:
            maior[doc.fonte, doc.quando] = d
    pares = sorted(
        (
            # primeiro a empresa conhecida dos dois lados; a linha sem CNPJ fica com o que sobrar
            2 if linha.cnpj is None else int(doc.cnpj is None),
            abs(linha.valor - doc.valor),
            d in primeira,
            *(n, d),
        )
        for n, linha in enumerate(linhas)
        for d, doc in enumerate(docs)
        if linha.quando == doc.quando
        and (linha.cnpj == doc.cnpj or None in (linha.cnpj, doc.cnpj))
        and (d not in primeira or _parecidos(linha.valor, doc.valor))
    )
    da_linha: dict[int, int] = {}
    livres = set(range(len(docs)))
    for *_, n, d in pares:
        if n not in da_linha and d in livres:
            da_linha[n] = d
            livres.remove(d)
    com_linha = {d for n, d in da_linha.items() if _parecidos(linhas[n].valor, docs[d].valor)}
    outras = [linha.valor for n, linha in enumerate(linhas) if da_linha.get(n) not in com_linha]
    for d, p in primeira.items():
        if d in com_linha and p not in com_linha and prova is not _por_valor:
            com_linha.add(p)
            if not any(_parecidos(soma, docs[p].valor) for soma in _somas(outras)):
                com_linha.remove(d)  # a linha é da primeira, e a repetida é a segunda leitura
    segundas = primeira.keys() - com_linha
    return (
        [(f, docs[da_linha[n]] if n in da_linha else None) for n, f in enumerate(linhas)],
        [doc for d, doc in enumerate(docs) if d not in segundas],
        [docs[d] for d in sorted(segundas)],
    )


@dataclass(frozen=True)
class _Periodo:
    """O ano, um mês ou um dia: as linhas declaradas sem documento e os comprovantes."""

    daqui: _Valores  # as linhas com esta data
    de_dentro: _Valores  # as com as datas que ela inclui
    docs: Mapping[str | None, list[Decimal]]  # os comprovantes, por empresa
    ambos: bool

    @property
    def abertas(self) -> _Valores:
        """O total já inclui os pagamentos datados: conta o maior dos dois lados. Contam ``ambos``
        para comparar o que os documentos comprovam."""
        if self.ambos:
            return self.daqui + self.de_dentro
        return max(self.daqui, self.de_dentro, key=_soma)


def _no_periodo(
    fatos: Iterable[_Fato], dentro: Sequence[_Periodo], ctx: _Contexto, prova: _Prova, ambos: bool
) -> _Periodo:
    """``fatos`` têm a data do período; ``dentro`` são os períodos que ele inclui."""
    pares, lidos, segundas = _conciliados(fatos, ctx, prova)
    linhas = tuple(linha.valor for linha, _ in pares)
    docs: dict[str | None, list[Decimal]] = defaultdict(list)
    for f in lidos:
        docs[f.cnpj].append(f.valor)
    # a segunda leitura de outro valor só comprova linhas que somam exatamente o valor dela
    vias = {(f.fonte, f.valor) for f in segundas} - {(f.fonte, f.valor) for f in lidos}
    datados: dict[str | None, list[Decimal]] = defaultdict(list)
    for p in dentro:
        for cnpj, valores in p.docs.items():
            datados[cnpj] += valores
    informe = {cnpj: _soma(docs[cnpj]) for cnpj in [*docs, *datados]}
    recibos = {cnpj: _soma(valores) for cnpj, valores in datados.items() if cnpj}

    # Para as linhas desta data, os recibos das datas de dentro contam pelo valor: o que passam do
    # informe da empresa ou, no lugar dele, inteiros
    soltos = _soma(datados[None])
    a_mais = _soma(max(ZERO, v - informe[c]) for c, v in recibos.items())
    todos = _valores(v for valores in docs.values() for v in valores)
    if prova is _com_valor_igual:
        todos = _valores([*todos, *(v for _, v in vias)])
    opcoes = [_menos(prova(todos, linhas), soltos + a_mais)]
    if maiores := {c for c, v in recibos.items() if v > informe[c]}:
        outros = _valores(v for c, valores in docs.items() if c not in maiores for v in valores)
        inteiros = _soma(recibos[c] for c in maiores)
        opcoes.append(_menos(prova(outros, linhas), soltos + inteiros))

    # Para as de dentro, o informe já inclui os recibos da empresa: só o resto dele comprova outro
    # pagamento, ou nenhum (a linha ZERO). A segunda leitura dele é o mesmo total
    de_dentro: _Valores = ()
    if abertas := [v for p in dentro for v in p.abertas]:
        restos = [informe[c] - v for c, v in recibos.items() if informe[c] > v]
        sem_recibo = [v for c, valores in docs.items() if c not in recibos for v in valores]
        nenhum = [ZERO] * len(restos)
        sem = prova(_valores([*sem_recibo, *restos]), _valores([*abertas, *nenhum]))
        de_dentro = tuple(filter(None, sem))
    return _Periodo(
        daqui=min(opcoes, key=_soma),
        de_dentro=de_dentro,
        # o informe e os recibos de uma empresa são a mesma renda; sem o CNPJ, não se sabe
        docs={
            cnpj: max(docs[cnpj], datados[cnpj], key=_soma) if cnpj else docs[None] + datados[None]
            for cnpj in informe
        },
        ambos=ambos,
    )


def _sem_documento(
    fatos: Iterable[_Fato], ctx: _Contexto, prova: _Prova, *, ambos: bool = False
) -> Decimal:
    """Quanto das linhas do ano os documentos destes fatos não comprovam: primeiro as de cada dia,
    as que sobram com o documento do mês, e as que sobram com o do ano."""
    datas = _por_data(fatos)
    meses: dict[str, list[str]] = defaultdict(list)
    for quando in sorted(filter(None, datas)):
        meses[quando[:7]].append(quando)

    def periodo(quando: str, dentro: Sequence[_Periodo] = ()) -> _Periodo:
        return _no_periodo(datas.get(quando, []), dentro, ctx, prova, ambos)

    do_ano = periodo(
        "", [periodo(m, [periodo(d) for d in dias if d != m]) for m, dias in meses.items()]
    )
    return _soma(do_ano.abertas)


type _Custo = tuple[Decimal, Decimal, Decimal]  # sem valor igual, sem valor parecido, a falta
type _Conta = Callable[[Sequence[_Fato], _Contexto], Decimal]  # a falta de uma empresa sozinha


def _custos(
    cnpj: str | None, fatos: list[_Fato], sem_cnpj: Sequence[_Fato], ctx: _Contexto
) -> list[_Custo]:
    """O de cada conjunto dos fatos sem CNPJ, se eles são desta empresa: quanto dela fica sem
    documento de valor igual, sem documento de valor parecido e sem o mais próximo (a falta)."""

    def sem(prova: _Prova, conjunto: int, *, ambos: bool = True) -> Decimal:
        dela = (f for n, f in enumerate(sem_cnpj) if conjunto >> n & 1)
        return _sem_documento([*fatos, *dela], ctx, prova, ambos=ambos)

    def falta(conjunto: int) -> Decimal:
        return min(sem(p, conjunto, ambos=False) for p in (_com_o_mais_proximo, _com_valor_igual))

    # com o CNPJ dos dois lados, o documento é daquela linha, qualquer que seja o valor
    certo = sem(_com_o_mais_proximo, 0)
    custos = [(certo, certo, falta(0))]
    for conjunto in range(1, 1 << len(sem_cnpj)):
        # um documento a mais nunca piora a prova, e uma linha a mais, no máximo o valor dela
        antes = [
            (custos[conjunto ^ 1 << n], ZERO if ctx.do_ano(f) else f.valor)
            for n, f in enumerate(sem_cnpj)
            if conjunto >> n & 1
        ]
        if any(not any(custo) and not a_mais for custo, a_mais in antes):
            custos.append((ZERO, ZERO, ZERO))
            continue
        igual, parecido = (sem(p, conjunto) for p in (_com_valor_igual, _com_valor_parecido))
        custos.append(
            (
                min(igual, *(custo[0] + a_mais for custo, a_mais in antes)),
                min(parecido, *(custo[1] + a_mais for custo, a_mais in antes)),
                falta(conjunto),
            )
        )
    return custos


def _falta(fatos: Iterable[_Fato], ctx: _Contexto) -> Decimal:
    """Da soma certa, o que nenhum documento do ano pode comprovar."""
    fatos = list(fatos)
    falta = _comparada(fatos, ctx)
    return _ao_menos(fatos, ctx) if falta is None else falta


def _comparada(fatos: list[_Fato], ctx: _Contexto) -> Decimal | None:
    """Cada fato sem CNPJ é de uma das empresas com renda declarada, ou de outra. Se alguma divisão
    deles dá documento a cada linha, nada falta. Senão, vale a que deixa menos renda sem documento de
    valor igual e, no empate, sem documento de valor parecido. ``None``: há divisões demais."""
    empresas = _grupos(fatos, lambda f: f.cnpj)
    sem_cnpj = empresas.pop(None, [])
    declaradas = {c: fs for c, fs in empresas.items() if not all(map(ctx.do_ano, fs))}
    outras = [f for c, fs in empresas.items() if c not in declaradas for f in fs]
    if not declaradas:
        outras, sem_cnpj = fatos, []
    if _divisoes([outras, *declaradas.values()], sem_cnpj, ctx) > MAX_DIVISOES:
        return None
    conjuntos = range(1 << len(sem_cnpj))
    melhor = _custos(None, outras, sem_cnpj, ctx)
    menor = [falta for *_, falta in melhor]
    for cnpj, fs in declaradas.items():
        custos = _custos(cnpj, fs, sem_cnpj, ctx)
        menor = [min(menor[c ^ p] + custos[p][2] for p in (0, *_partes(c))) for c in conjuntos]
        melhor = [
            min(
                (igual + custos[p][0], parecido + custos[p][1], falta + custos[p][2])
                for p in (0, *_partes(c))
                for igual, parecido, falta in [melhor[c ^ p]]
            )
            for c in conjuntos
        ]
    return melhor[-1][2] if menor[-1] else ZERO


def _ao_menos(fatos: list[_Fato], ctx: _Contexto) -> Decimal:
    """A falta, com divisões demais para comparar. Uma empresa em dia só muda a conta das outras pela
    sobra dos documentos dela para uma linha sem CNPJ: da maior para a menor, ela fica com os
    ``_totais``, até a comparação caber. Se não cabe, vale a maior de três contas: as faltas das
    empresas, cada uma sozinha, menos o que os documentos sem CNPJ comprovam, cada um na empresa em
    que mais ajuda e com a data dele; as faltas menos o que todos eles, juntos, comprovam das empresas
    que mais ajudam, tantas quantos eles são: dois da mesma data não abatem a mesma linha; e, se há
    linha sem CNPJ, tudo junto, pelo valor."""
    _, docs, segundas = _conciliados(fatos, ctx, _por_valor)
    leituras = {(f.fonte, f.quando, f.valor) for f in docs}
    copias = [f for f in segundas if (f.fonte, f.quando, f.valor) in leituras]
    if copias:  # não comprovam nada: sem elas, a conta pode caber
        return _falta([f for f in fatos if f not in copias], ctx)
    empresas = _grupos(fatos, lambda f: f.cnpj)
    soltos = empresas.pop(None, [])
    sem_cnpj = [f for f in soltos if ctx.do_ano(f)]
    linhas_soltas = [f for f in soltos if not ctx.do_ano(f)]
    podem_faltar = [*soltos]
    faltas: list[Decimal] = []
    ajuda = {f.id: ZERO for f in sem_cnpj}  # a de cada um, sozinho
    juntas: list[Decimal] = []  # em cada empresa, a de todos eles

    def cabe(fs: Sequence[_Fato]) -> bool:
        # a mesma conta sem os documentos sem CNPJ e com cada um: a diferença é só a ajuda dele
        contas = [_divisoes([[*fs, *um]], (), ctx) for um in ([], *([f] for f in sem_cnpj))]
        return max(contas) * len(contas) <= MAX_DIVISOES

    maiores = sorted(empresas.items(), key=lambda e: (-_divisoes([e[1]], (), ctx), str(e[0])))
    for cnpj, todos in maiores:
        lidos = [f for f in todos if f not in segundas]
        # a segunda leitura, de outro valor, só conta se a comparação couber com ela
        fs = todos if cabe(todos) else lidos
        conta: _Conta = _exata if cabe(fs) else _pelo_valor
        faltas.append(falta := conta(fs, ctx))
        if falta:
            podem_faltar += fs
            if not sem_cnpj:
                continue
            nela = {f.id: falta - conta([*fs, f], ctx) for f in sem_cnpj}
            ajuda = {i: max(antes, nela[i]) for i, antes in ajuda.items()}
            com_todos = [*fs, *sem_cnpj]
            if _divisoes([com_todos], (), ctx) <= MAX_DIVISOES:
                juntos = falta - _exata(com_todos, ctx)
            else:  # pelo valor dos dois lados: a diferença é só a ajuda deles
                juntos = _pelo_valor(fs, ctx) - _pelo_valor(com_todos, ctx)
            juntas.append(min(falta, max(ZERO, juntos, *nela.values())))
            continue
        totais = _totais(lidos, soltos, ctx, conta) if linhas_soltas else []
        if len(totais) < len(fs) and not conta(totais, ctx):
            fatos = [*(f for f in fatos if f.cnpj != cnpj), *totais]
            if (comparada := _comparada(fatos, ctx)) is not None:
                return comparada
    juntas.sort(reverse=True)
    # um documento não comprova mais do que o valor dele ou do que a linha que é a dele
    pares, *_ = _conciliados(podem_faltar, ctx, _por_valor)
    da_linha = {doc.id: linha.valor for linha, doc in pares if doc}
    ajudas = (min(ajuda[f.id], max(f.valor, da_linha.get(f.id, ZERO))) for f in sem_cnpj)
    das_empresas = _soma(faltas) - _soma(ajudas)
    return max(
        das_empresas if _e_falta(das_empresas, (linha.valor for linha, _ in pares)) else ZERO,
        _soma(faltas) - _soma(juntas[: len(sem_cnpj)]),
        _pelo_valor(fatos, ctx) if linhas_soltas else ZERO,
    )


def _totais(
    fatos: Sequence[_Fato], soltos: Sequence[_Fato], ctx: _Contexto, conta: _Conta
) -> list[_Fato]:
    """Uma empresa em dia com menos fatos e a mesma sobra para os sem CNPJ: em cada data que alcança
    um deles, uma linha para cada documento; as outras datas contam juntas, com um documento só."""
    datas = {f.data for f in (*fatos, *soltos)}
    # a data de um fato sem CNPJ, o mês e o ano dela
    alcancam = datas & {p for f in soltos for p in ("", f.data[:7], f.data)}
    periodos = sorted(alcancam, key=len, reverse=True)

    def periodo(f: _Fato) -> tuple[str | None, bool]:
        menor = next((p for p in periodos if f.data.startswith(p)), None)
        return menor, f.data == menor

    totais: list[_Fato] = []
    for (_, alcanca), fs in _grupos(fatos, periodo).items():
        linhas = [f for f in fs if not ctx.do_ano(f)]
        docs = [f for f in fs if ctx.do_ano(f)]
        data = max(f.data for f in fs)
        if docs and not alcanca:
            docs = [replace(docs[0], valor=_somadas(docs), quando=data)]
        # o que os documentos destas datas não comprovam, os dos períodos que as incluem comprovam
        abertas = conta(fs, ctx)
        incluem = [f for f in fatos if ctx.do_ano(f) and data.startswith(f.data)]
        valores = [
            *_por_documento(_somadas(linhas) - abertas, docs),
            *_por_documento(abertas, incluem),
        ]
        resumo = [*docs, *(replace(linhas[0], valor=v, quando=data or None) for v in valores)]
        totais += resumo if len(resumo) < len(fs) else fs
    return totais


def _por_documento(valor: Decimal, docs: Iterable[_Fato]) -> list[Decimal]:
    """``valor`` em uma linha para cada documento, do maior ao menor, até o valor dele. O que passa de
    todos é diferença para o documento, e não outra renda."""
    partes = []
    for doc in sorted((f.valor for f in docs), reverse=True):
        partes.append(min(valor, doc))
        valor -= partes[-1]
    return [parte for parte in partes or [valor] if parte]


def _somadas(fatos: Iterable[_Fato]) -> Decimal:
    """A soma do ano, em que o total de um período já inclui os valores com as datas dele."""
    return _ano({quando: _total(fs) for quando, fs in _por_data(fatos).items()})


def _exata(fatos: Sequence[_Fato], ctx: _Contexto) -> Decimal:
    return min(_sem_documento(fatos, ctx, p) for p in (_com_o_mais_proximo, _com_valor_igual))


def _pelo_valor(fatos: Sequence[_Fato], ctx: _Contexto) -> Decimal:
    """A diferença entre a linha e o documento dela também é divergência, e não falta."""
    pares, docs, _ = _conciliados(fatos, ctx, _por_valor)
    linhas = [replace(f, valor=min(f.valor, doc.valor)) if doc else f for f, doc in pares]
    return _sem_documento([*docs, *linhas], ctx, _por_valor)


def _divisoes(grupos: Iterable[Iterable[_Fato]], sem_cnpj: Sequence[_Fato], ctx: _Contexto) -> int:
    """Quantas divisões ``_falta`` compara, no máximo: as dos fatos sem CNPJ entre as empresas e, em
    cada uma, as das linhas entre os documentos."""

    def conta(fatos: Iterable[_Fato]) -> tuple[int, int]:
        docs = [f for f in fatos if ctx.do_ano(f)]
        com_recibo = {f.cnpj for f in docs if f.quando}  # a linha ZERO
        return len(docs), sum(not ctx.do_ano(f) for f in fatos) + len(com_recibo)

    soltos, soltas = conta(sem_cnpj)
    total = 0
    for docs, linhas in map(conta, grupos):
        # cada linha fica com um dos documentos, com outro ou com nenhum
        cada = min(docs + soltos + 1, 3) ** linhas
        total += 2 ** (len(sem_cnpj) + soltas) * cada + 3 ** len(sem_cnpj)
    return total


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
    versao: ClassVar[str] = "v15-0.3"  # 0.3: com linhas demais, cada empresa na sua conta (#262)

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
