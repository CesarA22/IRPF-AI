"""V14: lucros acima de R$ 50 mil no mês sem retenção nem ata (#132, Lei nº 15.270/2025).

"Lucros pagos pela mesma empresa à mesma pessoa física acima de R$ 50 mil no mês exigem
retenção de 10% ou ata que aprove lucros apurados até 2025" (art. 6º-A da Lei nº 9.250: o
limite é por mês, sobre o TOTAL pago pela mesma PJ à mesma PF, § 2º; o § 3º exclui os lucros
apurados até 2025 com distribuição aprovada até 31/12/2025). O limite vem do nó
``Verificacao`` (``limite_brl``); a vigência (``ano_inicio`` 2026) e a base legal são do motor.

- **Fatos:** ``FatoFiscal`` ``lucros_dividendos`` do dossiê, fora das linhas do e-CAC, do
  ano-calendário dele.
- **Soma, em código (``Decimal``):** por CNPJ da ``CONTRAPARTE``, beneficiário (o
  ``id_pseudonimo`` do ``BENEFICIARIO``, que precisa ser titular ou dependente do dossiê:
  conferido, nunca por nome) e mês (``AAAA-MM`` de ``data_pagamento``, ou ``periodo``).
  "Acima" é estrito: R$ 50.000,00 exatos não passam. Empresas diferentes não se somam.
- **Atendido:** retenção somada no mês ≥ 10% do total (±0,01), ou ata
  (TD-ATA-APROVACAO-LUCROS) da mesma PJ no dossiê (emitida por ela ou de onde o fato saiu). A
  ata vale pela presença: o conteúdo (apuração até 2025, aprovação até 31/12/2025) é o que o
  tipo de documento define, e o Extrator ainda não lê os campos dela.
- **Achado, um por pagamento do mês acima do limite:** ``pendente`` sem retenção nem ata;
  ``divergente`` com retenção parcial (o esperado, 10% do total, contra o retido).
- **Sem mês:** o pagamento que sozinho passa do limite vale como o mês dele; o que só poderia
  passar somado (a outro pagamento da mesma PJ e beneficiário) fica ``inconclusivo``, como
  o pagamento com mês que só passaria somado aos sem mês. Sem CNPJ ou beneficiário conferido,
  o pagamento não se soma a nenhum outro.

O achado cita o informe (o documento de onde o fato saiu) e os tipos que a V14 CONFRONTA
(informe e ata); o status deles vai em ``status_grafo1``. Tipo sem CONFRONTA (ou rejeitado)
não é usado: sem o da ata, só a retenção atende.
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

INFORME = "TD-INFORME-RENDIMENTOS-PJ"
ATA = "TD-ATA-APROVACAO-LUCROS"
NATUREZA = "lucros_dividendos"
LIMITE_PADRAO = Decimal("50000")
ALIQUOTA = Decimal("0.10")
TOLERANCIA = Decimal("0.01")
CENTAVO = Decimal("0.01")
MOTIVO_SEM_MES = (
    "há pagamento de lucros da mesma empresa ao mesmo beneficiário sem o mês: a soma mensal"
    " não pode ser conferida"
)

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
    documentos: tuple[tuple[str, str], ...]  # (hash, tipo)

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


def _mes(f: Mapping[str, Any]) -> str | None:
    data = f.get("data")
    if data and str(data) not in ("", "null") and len(str(data)) >= 7:
        return str(data)[:7]
    periodo = f.get("periodo")
    return str(periodo)[:7] if periodo else None


def _pagamentos(r: Mapping[str, Any]) -> list[_Pagamento]:
    ano = r["ano"]
    saida = []
    for f in r["fatos"]:
        valor = _decimal(f["valor"])
        if valor is None or valor <= 0:
            continue
        mes = _mes(f)
        if mes is not None and (ano is None or mes[:4] != str(ano)):
            continue  # de outro ano-calendário: fora da V14 (o período é da V11)
        cnpjs, beneficiarios = set(f["cnpjs"]) - {None}, set(f["beneficiarios"]) - {None}
        conferido = len(cnpjs) == 1 and len(beneficiarios) == 1
        saida.append(
            _Pagamento(
                id=f["id"],
                valor=valor,
                imposto=_decimal(f["imposto"]) or Decimal(0),
                mes=mes,
                chave=(cnpjs.pop(), beneficiarios.pop()) if conferido else None,
                documentos=tuple((x["hash"], x["tipo"]) for x in f["documentos"]),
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
class _Grupo:
    """Os pagamentos da mesma PJ ao mesmo beneficiário num mês (ou um pagamento solto)."""

    pagamentos: list[_Pagamento]

    @property
    def total(self) -> Decimal:
        return sum((p.valor for p in self.pagamentos), Decimal(0))

    @property
    def retido(self) -> Decimal:
        return sum((p.imposto for p in self.pagamentos), Decimal(0))


def _avaliar(r: Mapping[str, Any]) -> list[Achado]:
    tipos: dict[str, Sequence[str]] = {x["tipo"]: x["status"] for x in r["tipos"]}
    limite = _decimal(r["limite"]) or LIMITE_PADRAO
    pagamentos = _pagamentos(r)
    com_ata = ATA in tipos
    atas_por_cnpj: dict[str, list[str]] = defaultdict(list)
    for ata in r["atas"]:
        for cnpj in set(ata["cnpjs"]) - {None}:
            atas_por_cnpj[cnpj].append(ata["hash"])

    def atas(p: _Pagamento) -> list[str]:
        if not com_ata:
            return []
        proprias = [h for h, t in p.documentos if t == ATA]
        da_pj = atas_por_cnpj.get(p.chave[0], []) if p.chave else []
        return sorted({*proprias, *da_pj})

    # grupos com mês: (chave, mês); o pagamento sem chave conferida é um grupo sozinho
    grupos: dict[Any, _Grupo] = {}
    sem_mes: dict[tuple[str, str], list[_Pagamento]] = defaultdict(list)
    for p in pagamentos:
        if p.mes is None:
            if p.chave:
                sem_mes[p.chave].append(p)
            continue
        k = (p.chave, p.mes) if p.chave else (p.id, p.mes)
        grupos.setdefault(k, _Grupo([])).pagamentos.append(p)

    def soma_sem_mes(chave: tuple[str, str] | None) -> Decimal:
        return sum((x.valor for x in sem_mes.get(chave, [])), Decimal(0)) if chave else Decimal(0)

    maior_mes: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for (chave, _), g in grupos.items():
        if isinstance(chave, tuple):
            maior_mes[chave] = max(maior_mes[chave], g.total)

    achados: list[Achado] = []
    for g in grupos.values():
        chave = g.pagamentos[0].chave
        if g.total > limite:
            achados += _sujeitos(g, limite, tipos, atas)
        elif chave and g.total + soma_sem_mes(chave) > limite:
            achados += [_talvez(p, tipos, atas) for p in g.pagamentos if _sem_excecao(p, atas)]
    for chave, soltos in sem_mes.items():
        resto = soma_sem_mes(chave)
        for p in soltos:
            if p.valor > limite:
                achados += _sujeitos(_Grupo([p]), limite, tipos, atas)
            elif maior_mes[chave] + resto > limite and _sem_excecao(p, atas):
                achados.append(_talvez(p, tipos, atas))
    for p in pagamentos:  # sem mês e sem chave conferida: só o que passa sozinho
        if p.mes is None and p.chave is None and p.valor > limite:
            achados += _sujeitos(_Grupo([p]), limite, tipos, atas)
    return sorted(achados, key=lambda a: a.alvo)


def _sem_excecao(p: _Pagamento, atas: Any) -> bool:
    """Nem ata nem retenção própria de 10%: o que deixaria o pagamento em dia sozinho."""
    return not atas(p) and p.imposto < (p.valor * ALIQUOTA).quantize(CENTAVO) - TOLERANCIA


def _refs(tipos: Mapping[str, Sequence[str]]) -> tuple[set[str], tuple[str, ...]]:
    usados = {t for t in (INFORME, ATA) if t in tipos}
    return usados, tuple(f"TipoDocumento:{t}" for t in sorted(usados))


def _sujeitos(
    g: _Grupo, limite: Decimal, tipos: Mapping[str, Sequence[str]], atas: Any
) -> list[Achado]:
    """O grupo passa do limite: atendido com ata (de algum pagamento dele) ou retenção."""
    if any(atas(p) for p in g.pagamentos):
        return []
    esperado = (g.total * ALIQUOTA).quantize(CENTAVO)
    if g.retido >= esperado - TOLERANCIA:
        return []
    usados, refs = _refs(tipos)
    mes = g.pagamentos[0].mes or "sem mês informado"
    outros = [p.ref for p in g.pagamentos]
    achados = []
    for p in g.pagamentos:
        informe = next((h for h, t in p.documentos if t == INFORME), None)
        base = (
            f"Lucros de R$ {g.total:.2f} pagos pela mesma empresa ao mesmo beneficiário"
            f" em {mes}, acima de R$ {limite:.2f}"
        )
        comum: dict[str, Any] = {
            "verificacao": "V14",
            "alvo": p.ref,
            "documentos": tuple(f"Documento:{h}" for h, _ in p.documentos),
            "refs": (*refs, *(o for o in outros if o != p.ref)),
            "status_grafo1": _status(tipos, usados),
        }
        if g.retido <= 0:
            achados.append(
                Achado(
                    situacao="pendente",
                    explicacao=f"{base}: sem retenção de 10% e sem ata de lucros apurados"
                    " até 2025.",
                    **comum,
                )
            )
        else:
            achados.append(
                Achado(
                    situacao="divergente",
                    explicacao=f"{base}: retenção de R$ {g.retido:.2f}, abaixo dos 10% do"
                    f" total (R$ {esperado:.2f}), e sem ata de lucros apurados até 2025.",
                    valores=(
                        ValorComparado(
                            campo="irrf_lucros_mes",
                            unidade="BRL",
                            declarado=esperado,
                            no_documento=g.retido,
                            tolerancia=TOLERANCIA,
                            ref_declarado=p.ref,
                            ref_documento=f"Documento:{informe}" if informe else p.ref,
                        ),
                    ),
                    **comum,
                )
            )
    return achados


def _talvez(p: _Pagamento, tipos: Mapping[str, Sequence[str]], atas: Any) -> Achado:
    usados, refs = _refs(tipos)
    return Achado(
        verificacao="V14",
        alvo=p.ref,
        situacao="inconclusivo",
        motivo=MOTIVO_SEM_MES,
        explicacao=(
            "Lucros da mesma empresa ao mesmo beneficiário que só passariam de R$ 50 mil somados"
            " a pagamento sem o mês: não dá para conferir a soma mensal."
        ),
        documentos=tuple(f"Documento:{h}" for h, _ in p.documentos),
        refs=refs,
        status_grafo1=_status(tipos, usados),
    )


@registrar
class V14:
    codigo: ClassVar[str] = "V14"
    versao: ClassVar[str] = "v14-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {"dossie": dossie, "natureza": NATUREZA, "ecac": "ecac", "ata": ATA},
            timeout_s=10.0,
        )
        if not linhas:
            return []  # V14 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        return _avaliar(linhas[0])


__all__ = ["ATA", "CONSULTA", "INFORME", "MOTIVO_SEM_MES", "V14"]
