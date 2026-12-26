"""V14: lucros acima de R$ 50 mil no mês sem retenção nem ata (#132, Lei nº 15.270/2025).

"Lucros pagos pela mesma empresa à mesma pessoa física acima de R$ 50 mil no mês exigem
retenção de 10% ou ata que aprove lucros apurados até 2025" (art. 6º-A da Lei nº 9.250: o
limite é por mês, sobre o TOTAL pago pela mesma PJ à mesma PF, § 2º; o § 3º exclui os lucros
apurados até 2025 com distribuição aprovada até 31/12/2025). O limite vem do nó
``Verificacao`` (``limite_brl``); a vigência (``ano_inicio`` 2026) e a base legal são do motor.

- **Fatos:** ``FatoFiscal`` ``lucros_dividendos`` do dossiê, fora das linhas do e-CAC, do
  ano-calendário dele (o da data do pagamento; sem ela, o do próprio fato). O fato entra pelos
  documentos de onde saiu de um tipo que a V14 CONFRONTA (não rejeitado: o status vai em
  ``status_grafo1``); o que só tem documento de tipo rejeitado ou fora do CONFRONTA não entra na
  soma nem é citado. Sem documento, entra pela declaração. A ata ligada ao fato é citada, mas não
  o sustenta no lugar de outro documento: ela não diz o pagamento nem a retenção dele.
- **Soma, em código (``Decimal``):** por CNPJ de quem pagou (``regras.lucros``), beneficiário (o
  ``id_pseudonimo`` do ``BENEFICIARIO``, que precisa ser titular ou dependente do dossiê:
  conferido, nunca por nome) e mês (``AAAA-MM`` de ``data_pagamento``, ou ``periodo``).
  "Acima" é estrito: R$ 50.000,00 exatos não passam. Empresas diferentes não se somam.
- **O mesmo pagamento em mais de um documento conta uma vez** (#221): mesma empresa,
  beneficiário, data e valor, em documentos diferentes, ou num documento e na declaração. O que
  só diz o mês é o pagamento datado do mesmo valor. Vale a maior retenção lida, e o achado cita
  todos. Outro dia ou outro valor é outro pagamento, e duas linhas do mesmo documento também. Sem
  o mês nada se junta: é o total do ano (abaixo).
- **O que sustenta o achado:** ele só é aprovado se continua igual sem os documentos de tipo
  ainda proposto. Se só um deles mostra o pagamento ou a retenção, o achado sai sinalizado; se ele
  só repete o que outra leitura já diz, não muda nada. O valor comparado aponta para a leitura de
  onde a retenção saiu.
- **Atendido:** ata (TD-ATA-APROVACAO-LUCROS) emitida pela mesma PJ, no dossiê, pela presença
  (``regras.lucros``); a de outra empresa não vale, e a que não dá para conferir de quem é deixa
  o pagamento ``inconclusivo``. Ou a retenção: a do próprio pagamento (o ``imposto`` do fato, do
  mesmo documento), nunca a de outro documento da mesma PJ. O mês está em dia quando as
  retenções dos pagamentos dele somam 10% do total (±0,01; o § 2º manda recalcular no último
  pagamento); senão cada pagamento é conferido pela retenção própria, de 10% do valor dele.
- **Achado, um por pagamento do mês acima do limite sem a retenção própria:** ``pendente`` sem
  retenção nem ata; ``divergente`` com retenção parcial (os 10% do pagamento contra o retido,
  com o documento de onde o pagamento saiu de um lado). Cita os documentos de todo o mês.
- **Total anual não é pagamento:** sem data (o quadro 4.05 do informe é o total do ano), o
  valor nunca vale como "o mês dele". Com o total do ano da mesma PJ ao mesmo beneficiário até
  o limite, nenhum mês passou; acima, ``inconclusivo`` ("sem discriminação mensal dos
  pagamentos"), citando o informe, também para o pagamento com mês que só passaria somado ao
  sem mês. Sem CNPJ ou beneficiário conferido, o pagamento não se soma a nenhum outro.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.verificador.contrato import (
    Achado,
    LeitorGrafo,
    StatusGrafo1,
    ValorComparado,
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

INFORME = "TD-INFORME-RENDIMENTOS-PJ"
NATUREZA = "lucros_dividendos"
LIMITE_PADRAO = Decimal("50000")
ALIQUOTA = Decimal("0.10")
TOLERANCIA = Decimal("0.01")
CENTAVO = Decimal("0.01")
DECLARACAO = "declaração"  # a leitura do pagamento sem documento
MOTIVO_SEM_DISCRIMINACAO = "sem discriminação mensal dos pagamentos"
MOTIVO_ATA_SEM_EMPRESA = "há ata de lucros no dossiê sem como conferir se é da empresa que pagou"

CONSULTA: LiteralString = (
    """
MATCH (v:Verificacao:Normativo {codigo: 'V14'})
WHERE coalesce(v.status, 'proposto') <> 'rejeitado'
WITH v,
  COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    WHERE coalesce(c.status, 'proposto') <> 'rejeitado'
      AND coalesce(td.status, 'proposto') <> 'rejeitado'
    RETURN {tipo: td.codigo, status: [coalesce(c.status, 'proposto'),
                                      coalesce(td.status, 'proposto')]} AS x
  } AS tipos
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN toString(v.limite_brl) AS limite, tipos, d.ano_calendario AS ano,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {natureza: $natureza})
    WHERE coalesce(f.fonte_dado, 'declaracao') <> $ecac
    RETURN {id: f.id, valor: toString(f.valor), imposto: toString(f.imposto),
            data: toString(f.data_pagamento), periodo: f.periodo, ano: f.ano_calendario,
            cnpjs: """
    + CNPJS_DO_FATO
    + """,
            beneficiarios: [(f)-[:BENEFICIARIO]->(pf:PessoaFisica)
                            WHERE EXISTS { (pf)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }
                            | pf.id_pseudonimo],
            documentos: COLLECT {
              MATCH (f)-[:EXTRAIDO_DE]->(doc:Documento)-[:INTEGRA]->(d)
              WITH DISTINCT doc
              RETURN {hash: doc.hash, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido)} AS x
                ORDER BY x.hash
            }} AS fato ORDER BY fato.id
  } AS fatos,"""
    + ATAS_DO_DOSSIE
)


@dataclass(frozen=True)
class _Leitura:
    """O pagamento como um fato o traz."""

    fato: str
    imposto: Decimal
    documentos: tuple[tuple[str, str], ...]  # (hash, tipo), só de tipo do CONFRONTA; ou nenhum
    fontes: tuple[tuple[str, str], ...]  # os que a sustentam: nunca a ata; ou nenhum
    proposta: bool  # as fontes são todas de tipo ainda proposto

    @property
    def origem(self) -> frozenset[str]:
        """Os documentos que a sustentam, ou a declaração."""
        return frozenset(h for h, _ in self.fontes) or frozenset({DECLARACAO})


@dataclass(frozen=True)
class _Pagamento:
    leituras: tuple[_Leitura, ...]  # o fato e as repetições dele; a primeira é a da retenção
    valor: Decimal
    quando: str | None  # a data, ou só o mês
    cnpj: str | None
    chave: tuple[str, str] | None  # (CNPJ, beneficiário) conferidos; None: não se soma

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(x.fato for x in self.leituras)

    @property
    def documentos(self) -> tuple[tuple[str, str], ...]:
        return tuple(dict.fromkeys(d for x in self.leituras for d in x.documentos))

    @property
    def imposto(self) -> Decimal:
        return self.leituras[0].imposto

    @property
    def ref(self) -> str:
        return f"FatoFiscal:{self.ids[0]}"

    @property
    def mes(self) -> str | None:
        return self.quando[:7] if self.quando else None

    @property
    def esperado(self) -> Decimal:
        return (self.valor * ALIQUOTA).quantize(CENTAVO)

    @property
    def retencao_propria(self) -> bool:
        return self.imposto >= self.esperado - TOLERANCIA


def _decimal(bruto: Any) -> Decimal | None:
    if bruto is None or str(bruto) in ("", "null"):
        return None
    try:
        return Decimal(str(bruto))
    except InvalidOperation:
        return None


def _quando(f: Mapping[str, Any]) -> str | None:
    data = f.get("data")
    if data and str(data) not in ("", "null") and len(str(data)) >= 7:
        return str(data)
    periodo = f.get("periodo")
    return str(periodo) if periodo else None


def _pagamentos(r: Mapping[str, Any], tipos: Mapping[str, Sequence[str]]) -> list[_Pagamento]:
    ano = r["ano"]
    saida = []
    for f in r["fatos"]:
        valor = _decimal(f["valor"])
        if valor is None or valor <= 0:
            continue
        quando = _quando(f)
        if ano_do_fato(quando, f["ano"]) not in (None, str(ano)):
            continue  # de outro ano-calendário: fora da V14 (o período é da V11)
        lidos = [x for x in f["documentos"] if x["tipo"] != ATA] or f["documentos"]
        if lidos and not any(x["tipo"] in tipos for x in lidos):
            continue  # só documento de tipo rejeitado ou fora do CONFRONTA: não entra
        documentos = tuple((x["hash"], x["tipo"]) for x in f["documentos"] if x["tipo"] in tipos)
        fontes = tuple((h, t) for h, t in documentos if t != ATA)
        aprovadas = tuple((h, t) for h, t in fontes if _aprovado(tipos[t]))
        cnpj, beneficiario = um_so(f["cnpjs"]), um_so(f["beneficiarios"])
        leitura = _Leitura(
            fato=f["id"],
            imposto=_decimal(f["imposto"]) or Decimal(0),
            documentos=documentos,
            fontes=aprovadas or fontes,
            proposta=bool(fontes) and not aprovadas,
        )
        saida.append(
            _Pagamento(
                leituras=(leitura,),
                valor=valor,
                quando=quando,
                cnpj=cnpj,
                chave=(cnpj, beneficiario) if cnpj and beneficiario else None,
            )
        )
    return _sem_repeticao(saida)


def _sem_repeticao(pagamentos: Iterable[_Pagamento]) -> list[_Pagamento]:
    """Um só para cada pagamento, com a maior retenção lida. As leituras que dependem de tipo
    proposto vêm no fim: só se juntam aos pagamentos das outras, que não mudam por causa delas, ou
    acrescentam um. Entre as demais, primeiro as que trazem o dia, e depois as que só dizem o mês."""
    unicos: dict[Any, list[list[_Pagamento]]] = defaultdict(list)

    def ordem(p: _Pagamento) -> tuple[Any, ...]:
        # entre iguais, a maior retenção primeiro: as retenções se casam entre as leituras
        return (p.leituras[0].proposta, -len(p.quando or ""), -p.imposto, p.quando or "", p.ids)

    for p in sorted(pagamentos, key=ordem):
        iguais = unicos[(p.chave, p.valor) if p.chave and p.quando else p.ids]
        for vias in iguais:
            if all(_repete(p, v) for v in vias):
                vias.append(p)
                break
        else:
            iguais.append([p])
    return [_juntar(vias) for iguais in unicos.values() for vias in iguais]


def _repete(p: _Pagamento, v: _Pagamento) -> bool:
    """A mesma data, que uma delas pode só dizer até o mês, em leituras diferentes: duas linhas do
    mesmo documento, ou da declaração, são dois pagamentos."""
    a, b = p.quando or "", v.quando or ""
    outra = v.leituras[0]
    mesma_leitura = p.leituras[0].origem & {*outra.origem, *(h for h, _ in outra.documentos)}
    return not mesma_leitura and (a.startswith(b) or b.startswith(a))


def _juntar(vias: Sequence[_Pagamento]) -> _Pagamento:
    """As leituras do pagamento, a da maior retenção primeiro. No empate, a que não depende de
    tipo proposto e, entre essas, a que tem documento."""
    leituras = [x for p in vias for x in p.leituras]
    leituras.sort(key=lambda x: (-x.imposto, x.proposta, not x.fontes))
    return replace(vias[0], leituras=tuple(leituras))


def _aprovado(status: Iterable[str]) -> bool:
    return all(s == "aprovado" for s in status)


def _status(tipos: Mapping[str, Sequence[str]], usados: set[str]) -> tuple[StatusGrafo1, ...]:
    """Do CONFRONTA e do TipoDocumento citados: aprovado só se os dois o são."""
    vistos: set[StatusGrafo1] = {"aprovado" if _aprovado(tipos[t]) else "proposto" for t in usados}
    return tuple(sorted(vistos))


def _tipos_de(leituras: Sequence[_Leitura]) -> set[str]:
    """Os tipos que sustentam o que as leituras dizem. Se uma delas dispensa os propostos, a
    repetição num deles não enfraquece o achado."""
    sustentam = [x for x in leituras if not x.proposta] or leituras
    return {t for x in sustentam for _, t in x.fontes}


@dataclass
class _Contexto:
    tipos: Mapping[str, Sequence[str]]
    limite: Decimal
    atas: Atas  # nenhuma sem o CONFRONTA da ata: aí só a retenção atende

    def com_ata(self, p: _Pagamento) -> bool:
        return bool(self.atas.da_empresa(p.cnpj))

    def em_dia(self, p: _Pagamento) -> bool:
        """Ata da empresa, ou a retenção própria de 10%: em dia, qualquer que seja o mês."""
        return self.com_ata(p) or p.retencao_propria

    def citacoes(self, *afirmacoes: Sequence[_Leitura]) -> tuple[set[str], tuple[str, ...]]:
        """Os tipos que sustentam cada afirmação do achado (um pagamento, uma retenção), pelas
        leituras dela, e a ata (do CONFRONTA, não rejeitados)."""
        usados = {t for leituras in afirmacoes for t in _tipos_de(leituras)} | (
            {ATA} if ATA in self.tipos else set()
        )
        return usados, tuple(f"TipoDocumento:{t}" for t in sorted(usados))


def _avaliar(r: Mapping[str, Any]) -> list[Achado]:
    tipos: dict[str, Sequence[str]] = {x["tipo"]: x["status"] for x in r["tipos"]}
    atas = Atas.ler(r["atas"] if ATA in tipos else [])
    ctx = _Contexto(tipos, _decimal(r["limite"]) or LIMITE_PADRAO, atas)
    pagamentos = _pagamentos(r, tipos)

    meses: dict[Any, list[_Pagamento]] = defaultdict(list)  # (chave, mês); sem chave: sozinho
    sem_mes: dict[Any, list[_Pagamento]] = defaultdict(list)  # chave (ou os ids, sem chave)
    for p in pagamentos:
        dono = p.chave or p.ids
        if p.mes is None:
            sem_mes[dono].append(p)
        else:
            meses[(dono, p.mes)].append(p)

    def total(ps: Sequence[_Pagamento]) -> Decimal:
        return sum((p.valor for p in ps), Decimal(0))

    achados: list[Achado] = []
    for (dono, _), grupo in meses.items():
        possivel = [*grupo, *sem_mes.get(dono, [])]
        if total(grupo) > ctx.limite:
            achados += _mes_acima(grupo, ctx)
        elif total(possivel) > ctx.limite:  # só passaria somado ao que não tem mês
            achados += [_sem_discriminacao(p, possivel, ctx) for p in grupo if not ctx.em_dia(p)]
    for dono, sem_data in sem_mes.items():
        do_ano = [*sem_data, *(p for (d, _), g in meses.items() if d == dono for p in g)]
        if total(do_ano) > ctx.limite:  # total anual não é pagamento: falta o mês para conferir
            achados += [_sem_discriminacao(p, do_ano, ctx) for p in sem_data if not ctx.em_dia(p)]
    return sorted(achados, key=lambda a: a.alvo)


def _mes_acima(grupo: Sequence[_Pagamento], ctx: _Contexto) -> list[Achado]:
    """O mês passa do limite: em dia com ata ou com as retenções somando 10% do total."""
    if any(ctx.com_ata(p) for p in grupo):
        return []
    total_valor = sum((p.valor for p in grupo), Decimal(0))
    esperado_mes = (total_valor * ALIQUOTA).quantize(CENTAVO)
    if sum((p.imposto for p in grupo), Decimal(0)) >= esperado_mes - TOLERANCIA:
        return []  # § 2º: o recálculo no último pagamento cobre o mês
    mes = grupo[0].mes
    documentos = tuple(sorted({f"Documento:{h}" for p in grupo for h, _ in p.documentos}))
    base = (
        f"Lucros de {reais(total_valor)} pagos pela mesma empresa ao mesmo beneficiário em {mes},"
        f" acima de {reais(ctx.limite)}"
    )
    if atas := {h for p in grupo for h in ctx.atas.sem_empresa(p.cnpj)}:
        texto = f"{base}, sem a retenção de 10%: {MOTIVO_ATA_SEM_EMPRESA}."
        faltam = [p for p in grupo if not p.retencao_propria]
        return [_inconclusivo(p, grupo, ctx, MOTIVO_ATA_SEM_EMPRESA, texto, atas) for p in faltam]
    achados = []
    for p in grupo:
        if p.retencao_propria:
            continue  # a retenção é do próprio pagamento: este está em dia
        retencao = p.leituras[0]
        usados, tipos_ref = ctx.citacoes(*(o.leituras for o in grupo), [retencao])
        comum: dict[str, Any] = {
            "verificacao": "V14",
            "alvo": p.ref,
            "documentos": documentos,  # todo o mês, sem repetição
            "refs": (*tipos_ref, *_outros(p, grupo)),
            "status_grafo1": _status(ctx.tipos, usados),
        }
        if p.imposto <= 0:
            achados.append(
                Achado(
                    situacao="pendente",
                    explicacao=f"{base}: este pagamento, de {reais(p.valor)}, não tem retenção"
                    " de 10% nem ata de lucros apurados até 2025.",
                    **comum,
                )
            )
            continue
        fonte = next((h for h, _ in retencao.fontes), None)
        achados.append(
            Achado(
                situacao="divergente",
                explicacao=f"{base}: este pagamento, de {reais(p.valor)}, tem retenção de"
                f" {reais(p.imposto)}, abaixo dos 10% ({reais(p.esperado)}), e não há ata de"
                " lucros apurados até 2025.",
                valores=(
                    ValorComparado(
                        campo="irrf_lucros_pagamento",
                        unidade="BRL",
                        declarado=p.esperado,
                        no_documento=p.imposto,
                        tolerancia=TOLERANCIA,
                        ref_declarado=p.ref,
                        # o documento de onde a retenção saiu, ou o fato, se foi a declaração
                        ref_documento=f"Documento:{fonte}" if fonte else p.ref,
                    ),
                ),
                **comum,
            )
        )
    return achados


def _outros(p: _Pagamento, soma: Iterable[_Pagamento]) -> Iterator[str]:
    """Os outros fatos da soma, e as repetições de cada um."""
    return (f"FatoFiscal:{i}" for o in soma for i in o.ids if i != p.ids[0])


def _sem_discriminacao(p: _Pagamento, soma: Sequence[_Pagamento], ctx: _Contexto) -> Achado:
    texto = (
        f"Lucros de {reais(p.valor)} sem a data do pagamento (ou que só passariam de"
        f" {reais(ctx.limite)} somados a eles), da mesma empresa ao mesmo beneficiário, com o total"
        " do ano acima do limite: sem a discriminação mensal, não dá para conferir a soma do mês."
    )
    return _inconclusivo(p, soma, ctx, MOTIVO_SEM_DISCRIMINACAO, texto)


def _inconclusivo(
    p: _Pagamento,
    soma: Sequence[_Pagamento],
    ctx: _Contexto,
    motivo: str,
    explicacao: str,
    atas: Iterable[str] = (),
) -> Achado:
    """``soma``: os pagamentos que, juntos, passam do limite; o achado cita os outros. ``atas``:
    as que não dá para conferir, citadas para o consultor abrir."""
    usados, tipos_ref = ctx.citacoes(p.leituras)
    return Achado(
        verificacao="V14",
        alvo=p.ref,
        situacao="inconclusivo",
        motivo=motivo,
        explicacao=explicacao,
        documentos=tuple(
            f"Documento:{h}" for h in dict.fromkeys([*(h for h, _ in p.documentos), *sorted(atas)])
        ),
        refs=(*tipos_ref, *_outros(p, soma)),
        status_grafo1=_status(ctx.tipos, usados),
    )


@registrar
class V14:
    codigo: ClassVar[str] = "V14"
    versao: ClassVar[str] = "v14-0.3"  # 0.3: o pagamento repetido conta uma vez (#221)

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {"dossie": dossie, "natureza": NATUREZA, "ecac": "ecac", "ata": ATA},
            timeout_s=10.0,
        )
        if not linhas:
            return []  # V14 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        return _avaliar(linhas[0])


__all__ = [
    "ATA",
    "CONSULTA",
    "INFORME",
    "MOTIVO_ATA_SEM_EMPRESA",
    "MOTIVO_SEM_DISCRIMINACAO",
    "V14",
]
