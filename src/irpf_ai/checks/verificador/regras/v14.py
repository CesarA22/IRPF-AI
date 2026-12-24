"""V14: lucros acima de R$ 50 mil no mês sem retenção nem ata (#132, Lei nº 15.270/2025).

"Lucros pagos pela mesma empresa à mesma pessoa física acima de R$ 50 mil no mês exigem
retenção de 10% ou ata que aprove lucros apurados até 2025" (art. 6º-A da Lei nº 9.250: o
limite é por mês, sobre o TOTAL pago pela mesma PJ à mesma PF, § 2º; o § 3º exclui os lucros
apurados até 2025 com distribuição aprovada até 31/12/2025). O limite vem do nó
``Verificacao`` (``limite_brl``); a vigência (``ano_inicio`` 2026) e a base legal são do motor.

- **Fatos:** ``FatoFiscal`` ``lucros_dividendos`` do dossiê, fora das linhas do e-CAC, do
  ano-calendário dele. O fato entra pelos documentos de onde saiu de um tipo que a V14
  CONFRONTA (não rejeitado: o status vai em ``status_grafo1``); o que só tem documento de tipo
  rejeitado ou fora do CONFRONTA não entra na soma nem é citado. Sem documento, entra pela
  declaração.
- **Soma, em código (``Decimal``):** por CNPJ da ``CONTRAPARTE``, beneficiário (o
  ``id_pseudonimo`` do ``BENEFICIARIO``, que precisa ser titular ou dependente do dossiê:
  conferido, nunca por nome) e mês (``AAAA-MM`` de ``data_pagamento``, ou ``periodo``).
  "Acima" é estrito: R$ 50.000,00 exatos não passam. Empresas diferentes não se somam.
- **Atendido:** ata (TD-ATA-APROVACAO-LUCROS) da mesma PJ no dossiê (emitida por ela ou de
  onde o fato saiu), pela presença: o conteúdo (apuração até 2025, aprovação até 31/12/2025) é
  o que o tipo define, e o Extrator ainda não lê os campos dela. Ou a retenção: a do próprio
  pagamento (o ``imposto`` do fato, do mesmo documento), nunca a de outro documento da mesma
  PJ. O mês está em dia quando as retenções dos pagamentos dele somam 10% do total (±0,01; o
  § 2º manda recalcular no último pagamento); senão cada pagamento é conferido pela retenção
  própria, de 10% do valor dele.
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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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

INFORME = "TD-INFORME-RENDIMENTOS-PJ"
ATA = "TD-ATA-APROVACAO-LUCROS"
NATUREZA = "lucros_dividendos"
LIMITE_PADRAO = Decimal("50000")
ALIQUOTA = Decimal("0.10")
TOLERANCIA = Decimal("0.01")
CENTAVO = Decimal("0.01")
MOTIVO_SEM_DISCRIMINACAO = "sem discriminação mensal dos pagamentos"

CONSULTA: LiteralString = """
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
            data: toString(f.data_pagamento), periodo: f.periodo,
            cnpjs: [(f)-[:CONTRAPARTE]->(pj:PessoaJuridica) | pj.cnpj],
            beneficiarios: [(f)-[:BENEFICIARIO]->(pf:PessoaFisica)
                            WHERE EXISTS { (pf)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }
                            | pf.id_pseudonimo],
            documentos: COLLECT {
              MATCH (f)-[:EXTRAIDO_DE]->(doc:Documento)-[:INTEGRA]->(d)
              WITH DISTINCT doc
              RETURN {hash: doc.hash, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido)} AS x
                ORDER BY x.hash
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
class _Pagamento:
    id: str
    valor: Decimal
    imposto: Decimal
    mes: str | None
    chave: tuple[str, str] | None  # (CNPJ, beneficiário) conferidos; None: não se soma
    documentos: tuple[tuple[str, str], ...]  # (hash, tipo), só de tipo do CONFRONTA

    @property
    def ref(self) -> str:
        return f"FatoFiscal:{self.id}"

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


def _mes(f: Mapping[str, Any]) -> str | None:
    data = f.get("data")
    if data and str(data) not in ("", "null") and len(str(data)) >= 7:
        return str(data)[:7]
    periodo = f.get("periodo")
    return str(periodo)[:7] if periodo else None


def _pagamentos(r: Mapping[str, Any], tipos: Mapping[str, Sequence[str]]) -> list[_Pagamento]:
    ano = r["ano"]
    saida = []
    for f in r["fatos"]:
        valor = _decimal(f["valor"])
        if valor is None or valor <= 0:
            continue
        mes = _mes(f)
        if mes is not None and (ano is None or mes[:4] != str(ano)):
            continue  # de outro ano-calendário: fora da V14 (o período é da V11)
        documentos = tuple((x["hash"], x["tipo"]) for x in f["documentos"] if x["tipo"] in tipos)
        if f["documentos"] and not documentos:
            continue  # só documento de tipo rejeitado ou fora do CONFRONTA: não entra
        cnpjs, beneficiarios = set(f["cnpjs"]) - {None}, set(f["beneficiarios"]) - {None}
        conferido = len(cnpjs) == 1 and len(beneficiarios) == 1
        saida.append(
            _Pagamento(
                id=f["id"],
                valor=valor,
                imposto=_decimal(f["imposto"]) or Decimal(0),
                mes=mes,
                chave=(cnpjs.pop(), beneficiarios.pop()) if conferido else None,
                documentos=documentos,
            )
        )
    return saida


def _status(tipos: Mapping[str, Sequence[str]], usados: set[str]) -> tuple[StatusGrafo1, ...]:
    """Do CONFRONTA e do TipoDocumento citados: aprovado só se os dois o são."""
    vistos: set[StatusGrafo1] = {
        "aprovado" if all(s == "aprovado" for s in tipos[t]) else "proposto" for t in usados
    }
    return tuple(sorted(vistos))


@dataclass
class _Contexto:
    tipos: Mapping[str, Sequence[str]]
    limite: Decimal
    atas_por_cnpj: Mapping[str, Sequence[str]]

    def atas(self, p: _Pagamento) -> list[str]:
        if ATA not in self.tipos:
            return []  # sem o CONFRONTA da ata, só a retenção atende
        proprias = [h for h, t in p.documentos if t == ATA]
        da_pj = self.atas_por_cnpj.get(p.chave[0], []) if p.chave else []
        return sorted({*proprias, *da_pj})

    def em_dia(self, p: _Pagamento) -> bool:
        """Ata, ou a retenção própria de 10%: em dia, qualquer que seja o mês."""
        return bool(self.atas(p)) or p.retencao_propria

    def citacoes(self, pagamentos: Sequence[_Pagamento]) -> tuple[set[str], tuple[str, ...]]:
        """Os tipos de onde os pagamentos saíram e a ata (do CONFRONTA, não rejeitados)."""
        usados = {t for p in pagamentos for _, t in p.documentos} | (
            {ATA} if ATA in self.tipos else set()
        )
        return usados, tuple(f"TipoDocumento:{t}" for t in sorted(usados))


def _avaliar(r: Mapping[str, Any]) -> list[Achado]:
    tipos: dict[str, Sequence[str]] = {x["tipo"]: x["status"] for x in r["tipos"]}
    atas_por_cnpj: dict[str, list[str]] = defaultdict(list)
    for ata in r["atas"]:
        for cnpj in set(ata["cnpjs"]) - {None}:
            atas_por_cnpj[cnpj].append(ata["hash"])
    ctx = _Contexto(tipos, _decimal(r["limite"]) or LIMITE_PADRAO, atas_por_cnpj)
    pagamentos = _pagamentos(r, tipos)

    meses: dict[Any, list[_Pagamento]] = defaultdict(list)  # (chave, mês); sem chave: sozinho
    sem_mes: dict[Any, list[_Pagamento]] = defaultdict(list)  # chave (ou o id, sem chave)
    for p in pagamentos:
        dono = p.chave or p.id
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
    if any(ctx.atas(p) for p in grupo):
        return []
    total_valor = sum((p.valor for p in grupo), Decimal(0))
    esperado_mes = (total_valor * ALIQUOTA).quantize(CENTAVO)
    if sum((p.imposto for p in grupo), Decimal(0)) >= esperado_mes - TOLERANCIA:
        return []  # § 2º: o recálculo no último pagamento cobre o mês
    usados, tipos_ref = ctx.citacoes(grupo)
    mes = grupo[0].mes
    documentos = tuple(sorted({f"Documento:{h}" for p in grupo for h, _ in p.documentos}))
    base = (
        f"Lucros de {reais(total_valor)} pagos pela mesma empresa ao mesmo beneficiário em {mes},"
        f" acima de {reais(ctx.limite)}"
    )
    achados = []
    for p in grupo:
        if p.retencao_propria:
            continue  # a retenção é do próprio pagamento: este está em dia
        comum: dict[str, Any] = {
            "verificacao": "V14",
            "alvo": p.ref,
            "documentos": documentos,  # todo o mês, sem repetição
            "refs": (*tipos_ref, *(o.ref for o in grupo if o is not p)),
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
        fonte = next((h for h, t in p.documentos if t != ATA), None)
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
                        # a retenção é a do próprio pagamento: o documento de onde ele saiu
                        ref_documento=f"Documento:{fonte}" if fonte else p.ref,
                    ),
                ),
                **comum,
            )
        )
    return achados


def _sem_discriminacao(p: _Pagamento, soma: Sequence[_Pagamento], ctx: _Contexto) -> Achado:
    """``soma``: os pagamentos que, juntos, passam do limite; o achado cita os outros."""
    usados, tipos_ref = ctx.citacoes([p])
    return Achado(
        verificacao="V14",
        alvo=p.ref,
        situacao="inconclusivo",
        motivo=MOTIVO_SEM_DISCRIMINACAO,
        explicacao=(
            f"Lucros de {reais(p.valor)} sem a data do pagamento (ou que só passariam de"
            f" {reais(ctx.limite)} somados a eles), da mesma empresa ao mesmo beneficiário,"
            " com o total do ano acima do limite: sem a discriminação mensal, não dá para"
            " conferir a soma do mês."
        ),
        documentos=tuple(f"Documento:{h}" for h, _ in p.documentos),
        refs=(*tipos_ref, *(o.ref for o in soma if o is not p)),
        status_grafo1=_status(ctx.tipos, usados),
    )


@registrar
class V14:
    codigo: ClassVar[str] = "V14"
    versao: ClassVar[str] = "v14-0.2"  # 0.2: o inconclusivo cita os fatos da soma

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {"dossie": dossie, "natureza": NATUREZA, "ecac": "ecac", "ata": ATA},
            timeout_s=10.0,
        )
        if not linhas:
            return []  # V14 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        return _avaliar(linhas[0])


__all__ = ["ATA", "CONSULTA", "INFORME", "MOTIVO_SEM_DISCRIMINACAO", "V14"]
