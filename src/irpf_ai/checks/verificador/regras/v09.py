"""V09: saldos de abertura (#132).

"A situação em 31/12 na declaração anterior precisa bater com o saldo inicial dos informes e
extratos, na mesma base." Por item do dossiê (``ITEM_DO_DOSSIE``), em código (``Decimal``):

- **Declarado:** o ``Saldo`` de 31/12 do ano anterior ao do dossiê com ``fonte_dado``
  ``declaracao`` (a declaração anterior, ADR 0006; nos sintéticos, o saldo do ano anterior).
- **No documento:** o ``Saldo`` de 31/12 do ano anterior com ``fonte_dado = 'documento'``,
  ``EXTRAIDO_DE`` um documento que ``INTEGRA`` o dossiê e de um tipo que a V09 ``CONFRONTA``
  no Grafo 1 (informe financeiro, extrato bancário, posição de custódia). Nada de tipo fixo
  no código: o vínculo é lido do grafo, e o status dele vai em ``status_grafo1`` (só vínculo
  aprovado gera apontamento; o motor decide).
- **Mesma base e moeda** (nota técnica, seção 6.5): custo só se compara com custo, e BRL com
  BRL. Saldo do documento só em outra base (o mercado da posição de custódia contra o custo
  declarado) é ``inconclusivo``, NUNCA divergência.
- **Tolerância:** ``TOLERANCIA`` (R$ 0,01, o arredondamento de centavos). O seed deixa a
  tolerância da V09 em aberto até o especialista tributário (nota técnica, seção 8); a regra
  declara a sua, e ela vai em cada ``ValorComparado``.

Situações (um achado por item, só quando há saldo de abertura no documento):

- ``divergente``: na mesma base e moeda, algum saldo do documento difere do declarado além da
  tolerância; ou o documento traz saldo de abertura (custo, acima da tolerância) e a
  declaração anterior NÃO traz saldo do item (saldo ausente, comparado com zero), num dossiê
  que tem saldos da declaração anterior.
- ``inconclusivo``: só há saldo do documento em outra base ou moeda; há mais de um saldo
  declarado diferente na mesma base; ou o dossiê não tem saldo nenhum da declaração anterior
  (não há com o que comparar).
- Sem saldo de abertura no documento não há achado: a falta do documento é da V02/V04.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.escopo import ITEM_DO_DOSSIE
from irpf_ai.checks.verificador.contrato import (
    Achado,
    LeitorGrafo,
    Situacao,
    StatusGrafo1,
    ValorComparado,
    registrar,
)
from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR

TOLERANCIA = Decimal("0.01")  # R$: arredondamento de centavos (declarada na regra)
BASE_DA_DECLARACAO = "custo"  # Lei nº 9.250/1995: bens pelo valor de aquisição
MOTIVO_BASE = "saldo de abertura do documento só em outra base ou moeda que a declarada"
MOTIVO_DECLARADOS = "mais de um saldo de abertura declarado, com valores diferentes"
MOTIVO_SEM_ANTERIOR = "dossiê sem saldos da declaração anterior para comparar"

CONSULTA: LiteralString = (
    """
MATCH (d:Dossie:Contribuinte {id: $dossie})
MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
WHERE d.ano_calendario IS NOT NULL AND """
    + ITEM_DO_DOSSIE
    + """
WITH DISTINCT d, i, date({year: d.ano_calendario - 1, month: 12, day: 31}) AS abertura
RETURN i.id AS item,
  COLLECT {
    MATCH (i)-[:TEM_SALDO]->(s:Saldo)
    WHERE date(s.data) = abertura AND coalesce(s.fonte_dado, 'declaracao') = 'declaracao'
    OPTIONAL MATCH (s)-[:EXTRAIDO_DE]->(dd:Documento)
    WITH s, min(dd.hash) AS documento
    RETURN {id: s.id, valor: s.valor, base: coalesce(s.base, 'custo'),
            moeda: coalesce(s.moeda, 'BRL'), documento: documento} AS x ORDER BY x.id
  } AS declarados,
  COLLECT {
    MATCH (i)-[:TEM_SALDO]->(s:Saldo {fonte_dado: 'documento'})-[:EXTRAIDO_DE]->(doc:Documento)
          -[:INTEGRA]->(d)
    WHERE date(s.data) = abertura
    WITH s, doc, coalesce(doc.tipo_codigo, doc.tipo_extraido) AS tipo
    MATCH (v:Verificacao:Normativo {codigo: 'V09'})-[c:CONFRONTA]->
          (td:TipoDocumento:Normativo {codigo: tipo})
    WHERE tipo <> $declaracao_anterior
      AND coalesce(v.status, 'proposto') <> 'rejeitado'
      AND coalesce(c.status, 'proposto') <> 'rejeitado'
      AND coalesce(td.status, 'proposto') <> 'rejeitado'
    RETURN DISTINCT {id: s.id, valor: s.valor, base: s.base, moeda: coalesce(s.moeda, 'BRL'),
                     documento: doc.hash, tipo: tipo, status: coalesce(c.status, 'proposto')}
      AS x ORDER BY x.id
  } AS documentados,
  EXISTS {
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(:ItemPatrimonial)
          -[:TEM_SALDO]->(s2:Saldo)
    WHERE date(s2.data) = abertura AND coalesce(s2.fonte_dado, 'declaracao') = 'declaracao'
  } AS tem_anterior,
  COLLECT {
    MATCH (a:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(a.tipo_codigo, a.tipo_extraido) = $declaracao_anterior
    RETURN a.hash AS h ORDER BY h LIMIT 1
  } AS anterior
ORDER BY item
"""
)


def _dinheiro(v: Any) -> Decimal:
    return Decimal(str(v))


def _ref_declarado(x: dict[str, Any]) -> str:
    return f"Documento:{x['documento']}" if x.get("documento") else f"Saldo:{x['id']}"


def _achado(
    r: Any, dossie: str, situacao: Situacao, explicacao: str, *, motivo: str | None = None,
    valores: tuple[ValorComparado, ...] = (),
) -> Achado:  # fmt: skip
    docs = r["documentados"]
    status: tuple[StatusGrafo1, ...] = tuple(sorted({x["status"] for x in docs}))
    documentos = {f"Documento:{x['documento']}" for x in docs}
    documentos |= {f"Documento:{x['documento']}" for x in r["declarados"] if x.get("documento")}
    refs = (
        f"Dossie:{dossie}",
        *sorted({f"TipoDocumento:{x['tipo']}" for x in docs}),
        *(f"Saldo:{x['id']}" for x in (*r["declarados"], *docs)),
    )
    return Achado(
        verificacao="V09",
        alvo=f"ItemPatrimonial:{r['item']}",
        situacao=situacao,
        explicacao=explicacao,
        motivo=motivo,
        documentos=tuple(sorted(documentos)),
        refs=refs,
        valores=valores,
        status_grafo1=status,
    )


def _ausente(r: Any, dossie: str) -> Achado | None:
    """Documento com saldo de abertura e declaração anterior sem saldo do item."""
    if not r["tem_anterior"]:
        return _achado(r, dossie, "inconclusivo", "Sem saldos da declaração anterior.",
                       motivo=MOTIVO_SEM_ANTERIOR)  # fmt: skip
    na_base = [
        x for x in r["documentados"] if (x["base"], x["moeda"]) == (BASE_DA_DECLARACAO, "BRL")
    ]
    if not na_base:
        return _achado(r, dossie, "inconclusivo", "Saldo do documento em outra base.",
                       motivo=MOTIVO_BASE)  # fmt: skip
    ref = f"Documento:{r['anterior'][0]}" if r["anterior"] else f"Dossie:{dossie}"
    valores = tuple(
        ValorComparado(campo="saldo_abertura", unidade="BRL", declarado=Decimal(0),
                       no_documento=_dinheiro(x["valor"]), tolerancia=TOLERANCIA,
                       ref_declarado=ref, ref_documento=f"Documento:{x['documento']}")
        for x in na_base
    )  # fmt: skip
    if all(v.confere for v in valores):
        return None  # o documento mostra zero em 31/12: nada a apontar
    return _achado(
        r, dossie, "divergente",
        "Saldo inicial no documento sem saldo do item em 31/12 na declaração anterior.",
        valores=valores,
    )  # fmt: skip


def _comparar(r: Any, dossie: str) -> Achado | None:
    declarados: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for x in r["declarados"]:
        declarados[(x["base"], x["moeda"])].append(x)
    comparaveis = [x for x in r["documentados"] if (x["base"], x["moeda"]) in declarados]
    if not comparaveis:
        return _achado(r, dossie, "inconclusivo", "Saldo do documento em outra base.",
                       motivo=MOTIVO_BASE)  # fmt: skip
    valores: list[ValorComparado] = []
    for x in comparaveis:
        lado = declarados[(x["base"], x["moeda"])]
        if len({_dinheiro(y["valor"]) for y in lado}) > 1:
            return _achado(r, dossie, "inconclusivo", "Saldos declarados diferentes.",
                           motivo=MOTIVO_DECLARADOS)  # fmt: skip
        valores.append(
            ValorComparado(campo="saldo_abertura", unidade=x["moeda"],
                           declarado=_dinheiro(lado[0]["valor"]),
                           no_documento=_dinheiro(x["valor"]), tolerancia=TOLERANCIA,
                           ref_declarado=_ref_declarado(lado[0]),
                           ref_documento=f"Documento:{x['documento']}")
        )  # fmt: skip
    if all(v.confere for v in valores):
        return None
    return _achado(
        r, dossie, "divergente",
        "Saldo inicial do documento diferente da situação em 31/12 na declaração anterior.",
        valores=tuple(valores),
    )  # fmt: skip


def _avaliar(linhas: list[Any], dossie: str) -> list[Achado]:
    achados = []
    for r in linhas:
        if not r["documentados"]:
            continue  # sem saldo de abertura no documento: a falta é da V02/V04
        achado = _comparar(r, dossie) if r["declarados"] else _ausente(r, dossie)
        if achado is not None:
            achados.append(achado)
    return achados


@registrar
class V09:
    codigo: ClassVar[str] = "V09"
    versao: ClassVar[str] = "v09-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {"dossie": dossie, "declaracao_anterior": DECLARACAO_ANTERIOR},
            timeout_s=10.0,
        )
        return _avaliar(list(linhas), dossie)


__all__ = ["CONSULTA", "TOLERANCIA", "V09"]
