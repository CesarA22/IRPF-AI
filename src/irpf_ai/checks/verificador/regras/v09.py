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
MOTIVO_BASE = "saldo de abertura do documento sem base ou moeda comparável com a declarada"
MOTIVO_DECLARADOS = "mais de um saldo de abertura declarado, com valores diferentes"
MOTIVO_SEM_ANTERIOR = "dossiê sem saldos da declaração anterior para comparar"
_TD_ANTERIOR = "TipoDocumento:" + DECLARACAO_ANTERIOR

# O lado declarado é a declaração anterior: o vínculo (V09)-[:CONFRONTA]->(declaração
# anterior) e o próprio tipo são lidos e entram em ``status_grafo1``. Sem vínculo, não há
# aprovação comprovada: ``proposto`` (só sinaliza). A declaração citada é só a do dossiê e do
# ano de abertura (``ano_calendario`` = ano do dossiê - 1), nunca escolhida pelo hash.
CONSULTA: LiteralString = (
    """
MATCH (d:Dossie:Contribuinte {id: $dossie})
OPTIONAL MATCH (:Verificacao:Normativo {codigo: 'V09'})-[ca:CONFRONTA]->
               (ta:TipoDocumento:Normativo {codigo: $declaracao_anterior})
WITH d, CASE
    WHEN ca IS NULL THEN 'proposto'
    WHEN 'rejeitado' IN [coalesce(ca.status, 'proposto'), coalesce(ta.status, 'proposto')]
      THEN 'rejeitado'
    WHEN coalesce(ca.status, 'proposto') = 'aprovado' AND coalesce(ta.status, 'proposto') = 'aprovado'
      THEN 'aprovado'
    ELSE 'proposto' END AS status_anterior
MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
WHERE d.ano_calendario IS NOT NULL AND """
    + ITEM_DO_DOSSIE
    + """
WITH DISTINCT d, i, status_anterior,
     date({year: d.ano_calendario - 1, month: 12, day: 31}) AS abertura
RETURN i.id AS item, status_anterior,
  COLLECT {
    MATCH (i)-[:TEM_SALDO]->(s:Saldo)
    WHERE date(s.data) = abertura AND coalesce(s.fonte_dado, 'declaracao') = 'declaracao'
    RETURN {id: s.id, valor: s.valor, base: s.base, moeda: s.moeda,
            documentos: COLLECT {
              MATCH (s)-[:EXTRAIDO_DE]->(dd:Documento)-[:INTEGRA]->(d)
              WHERE coalesce(dd.tipo_codigo, dd.tipo_extraido) = $declaracao_anterior
                AND dd.ano_calendario = d.ano_calendario - 1
              RETURN DISTINCT dd.hash AS h ORDER BY h
            }} AS x ORDER BY x.id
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
    RETURN DISTINCT {id: s.id, valor: s.valor, base: s.base, moeda: s.moeda,
                     documento: doc.hash, tipo: tipo,
                     status: CASE WHEN coalesce(c.status, 'proposto') = 'aprovado'
                                   AND coalesce(td.status, 'proposto') = 'aprovado'
                                  THEN 'aprovado' ELSE 'proposto' END}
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
      AND a.ano_calendario = d.ano_calendario - 1
    RETURN DISTINCT a.hash AS h ORDER BY h
  } AS anterior
ORDER BY item
"""
)


def _dinheiro(v: Any) -> Decimal:
    return Decimal(str(v))


def _ref_unica(hashes: list[str], alternativa: str) -> str:
    """Uma só declaração do dossiê e do ano: ela é a ref; nenhuma ou várias, a alternativa
    (nunca a escolha de uma entre evidências incompatíveis)."""
    return f"Documento:{hashes[0]}" if len(hashes) == 1 else alternativa


def _chave(x: dict[str, Any]) -> tuple[str, str] | None:
    """Base e moeda do saldo; sem uma delas, não se compara (nada é presumido)."""
    return (x["base"], x["moeda"]) if x.get("base") and x.get("moeda") else None


def _achado(
    r: Any, dossie: str, situacao: Situacao, explicacao: str, *, docs: list[dict[str, Any]],
    declarados: list[dict[str, Any]], anteriores: tuple[str, ...] = (),
    motivo: str | None = None, valores: tuple[ValorComparado, ...] = (),
) -> Achado:  # fmt: skip
    """Cita e informa status SÓ dos saldos e documentos passados: no divergente, os que
    entraram na comparação; no inconclusivo, toda a evidência da incompatibilidade."""
    status: tuple[StatusGrafo1, ...] = tuple(
        sorted({r["status_anterior"], *(x["status"] for x in docs)})
    )
    documentos = {f"Documento:{x['documento']}" for x in docs}
    documentos |= {f"Documento:{h}" for x in declarados for h in x["documentos"]}
    documentos |= {f"Documento:{h}" for h in anteriores}
    refs = (
        f"Dossie:{dossie}",
        _TD_ANTERIOR,
        *sorted({f"TipoDocumento:{x['tipo']}" for x in docs}),
        *(f"Saldo:{x['id']}" for x in (*declarados, *docs)),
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
    todos = list(r["documentados"])
    if not r["tem_anterior"]:
        return _achado(r, dossie, "inconclusivo", "Sem saldos da declaração anterior.",
                       docs=todos, declarados=[], motivo=MOTIVO_SEM_ANTERIOR)  # fmt: skip
    na_base = [x for x in todos if _chave(x) == (BASE_DA_DECLARACAO, "BRL")]
    if not na_base:
        return _achado(r, dossie, "inconclusivo", "Saldo do documento em outra base.",
                       docs=todos, declarados=[], motivo=MOTIVO_BASE)  # fmt: skip
    anteriores = tuple(r["anterior"])
    ref = _ref_unica(list(anteriores), f"Dossie:{dossie}")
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
        docs=na_base, declarados=[], anteriores=anteriores, valores=valores,
    )  # fmt: skip


def _comparar(r: Any, dossie: str) -> Achado | None:
    todos_docs, todos_decl = list(r["documentados"]), list(r["declarados"])
    declarados: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for x in todos_decl:
        if (chave := _chave(x)) is not None:
            declarados[chave].append(x)
    pares = [(x, k) for x in todos_docs if (k := _chave(x)) is not None and k in declarados]
    if not pares:
        return _achado(r, dossie, "inconclusivo", "Saldo do documento em outra base.",
                       docs=todos_docs, declarados=todos_decl, motivo=MOTIVO_BASE)  # fmt: skip
    valores: list[ValorComparado] = []
    usados: dict[str, dict[str, Any]] = {}
    for x, chave in pares:
        lado = declarados[chave]
        if len({_dinheiro(y["valor"]) for y in lado}) > 1:
            return _achado(r, dossie, "inconclusivo", "Saldos declarados diferentes.",
                           docs=todos_docs, declarados=todos_decl,
                           motivo=MOTIVO_DECLARADOS)  # fmt: skip
        usados |= {y["id"]: y for y in lado}
        valores.append(
            ValorComparado(campo="saldo_abertura", unidade=chave[1],
                           declarado=_dinheiro(lado[0]["valor"]),
                           no_documento=_dinheiro(x["valor"]), tolerancia=TOLERANCIA,
                           ref_declarado=_ref_unica(lado[0]["documentos"], f"Saldo:{lado[0]['id']}"),
                           ref_documento=f"Documento:{x['documento']}")
        )  # fmt: skip
    if all(v.confere for v in valores):
        return None
    return _achado(
        r, dossie, "divergente",
        "Saldo inicial do documento diferente da situação em 31/12 na declaração anterior.",
        docs=[x for x, _ in pares], declarados=list(usados.values()), valores=tuple(valores),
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
