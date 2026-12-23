"""V03: DARFs sem comprovante (#132).

"Todo DARF da relação do e-CAC (códigos da V03) precisa de comprovante de arrecadação." O
contrato foi combinado com o Garimpo (ADR 0010):

- **Esperado:** cada linha da relação do e-CAC, um ``FatoFiscal`` do dossiê com
  ``fonte_dado = 'ecac'`` e natureza ``imposto_pago_darf``, de um código da V03 (os
  ``codigos_receita`` do nó ``Verificacao`` no Grafo 1, sem código fixo aqui).
- **Recebido:** o ``FatoFiscal`` ``imposto_pago_darf`` do dossiê que é ``EXTRAIDO_DE`` um
  ``Documento`` de tipo que a V03 CONFRONTA, fora a própria relação (o DARF), e que não é do
  e-CAC (``coalesce(fonte_dado, 'declaracao') <> 'ecac'``: vale o sintético sem
  ``fonte_dado`` e o da ingestão com ``'documento'``).
- **Casamento, em código:** a chave é código + período (AAAA-MM) + valor total (``Decimal``,
  tolerância de 1 centavo). Numa chave, com tantos comprovantes quanto linhas, tudo casa. Com
  menos, a data de pagamento desempata: a linha com a data de um comprovante casa com ele.
  Sobrou linha sem comprovante: ``pendente``. Sobrou linha que só casaria por chute (linhas
  iguais, inclusive na data, para menos comprovantes): ``inconclusivo`` para cada uma.

Um achado por linha esperada (o alvo é o fato do e-CAC), citando a relação e, quando houver,
os comprovantes candidatos. Elementos do Grafo 1 propostos vão em ``status_grafo1``;
rejeitados ficam fora.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, StatusGrafo1, registrar

RELACAO = "TD-RELACAO-DARFS"
NATUREZA = "imposto_pago_darf"
FONTE_ECAC = "ecac"
TOLERANCIA = Decimal("0.01")

CONSULTA: LiteralString = """
MATCH (v:Verificacao:Normativo {codigo: 'V03'})
WHERE coalesce(v.status, 'proposto') <> 'rejeitado'
WITH v, [c IN coalesce(v.codigos_receita, []) | toString(c)] AS codigos,
  COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    WHERE td.codigo <> $relacao
      AND coalesce(c.status, 'proposto') <> 'rejeitado'
      AND coalesce(td.status, 'proposto') <> 'rejeitado'
    RETURN {tipo: td.codigo, status: [coalesce(c.status, 'proposto'),
                                      coalesce(td.status, 'proposto')]} AS confronta
  } AS confrontados
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN codigos, confrontados,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {natureza: $natureza, fonte_dado: $ecac})
    OPTIONAL MATCH (f)-[:EXTRAIDO_DE]->(rel:Documento)
    RETURN {id: f.id, codigo: toString(f.codigo), periodo: f.periodo, valor: toString(f.valor),
            data: toString(f.data_pagamento), relacao: rel.hash} AS linha ORDER BY linha.id
  } AS esperados,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {natureza: $natureza})-[:EXTRAIDO_DE]->(doc:Documento)
    WHERE coalesce(f.fonte_dado, 'declaracao') <> $ecac
    RETURN {id: f.id, codigo: toString(f.codigo), periodo: f.periodo, valor: toString(f.valor),
            data: toString(f.data_pagamento), tipo: doc.tipo_codigo, hash: doc.hash}
      AS comprovante ORDER BY comprovante.id
  } AS recebidos
"""


@dataclass(frozen=True)
class _Linha:
    id: str
    codigo: str
    periodo: str
    valor: Decimal | None
    data: str | None  # AAAA-MM-DD
    documento: str | None  # hash do documento de onde a linha saiu

    def mesma_chave(self, outra: _Linha) -> bool:
        return (
            self.codigo == outra.codigo
            and self.periodo == outra.periodo
            and self.valor is not None
            and outra.valor is not None
            and abs(self.valor - outra.valor) <= TOLERANCIA
        )


def _valor(bruto: Any) -> Decimal | None:
    try:
        return Decimal(str(bruto)) if bruto is not None else None
    except InvalidOperation:
        return None


def _data(bruto: Any) -> str | None:
    return str(bruto)[:10] if bruto not in (None, "null") else None


def _linha(r: Any, documento: str | None) -> _Linha:
    return _Linha(
        id=str(r["id"]),
        codigo=str(r["codigo"]),
        periodo=str(r["periodo"]),
        valor=_valor(r["valor"]),
        data=_data(r["data"]),
        documento=documento,
    )


def _status(*listas: list[str]) -> tuple[StatusGrafo1, ...]:
    presentes = {s for lista in listas for s in lista}
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in presentes)


def _casar(linhas: list[_Linha], comprovantes: list[_Linha]) -> tuple[list[_Linha], list[_Linha]]:
    """Para uma chave: (sem comprovante, só por chute). A data de pagamento casa um comprovante
    com uma linha só quando aponta UMA linha (linhas iguais na data não se distinguem). O que
    sobra casa por contagem só quando há comprovante para cada linha restante."""
    livres = list(comprovantes)
    restantes = list(linhas)
    for c in list(livres):
        mesma_data = [x for x in restantes if c.data is not None and x.data == c.data]
        if len(mesma_data) == 1:
            restantes.remove(mesma_data[0])
            livres.remove(c)
    if not restantes:
        return [], []
    if not livres:
        return restantes, []  # nenhum comprovante sobrou: as linhas restantes não têm
    if len(livres) >= len(restantes):
        return [], []  # comprovante para cada linha que sobrou: casa sem escolha
    return [], restantes  # menos comprovantes que linhas, e a data não decide: seria chute


@registrar
class V03:
    codigo: ClassVar[str] = "V03"
    versao: ClassVar[str] = "v03-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {"dossie": dossie, "relacao": RELACAO, "natureza": NATUREZA, "ecac": FONTE_ECAC},
            timeout_s=10.0,
        )
        if not linhas:
            return []  # V03 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        r = linhas[0]
        codigos = {str(c) for c in r["codigos"]}
        tipos = {c["tipo"]: c["status"] for c in r["confrontados"]}
        if not tipos:
            return []  # sem tipo de comprovante aprovado ou proposto no CONFRONTA
        esperados = [_linha(e, e["relacao"]) for e in r["esperados"] if str(e["codigo"]) in codigos]
        comprovantes = [_linha(c, c["hash"]) for c in r["recebidos"] if c["tipo"] in tipos]
        status = _status(*tipos.values())
        grupos: dict[tuple[str, str], list[_Linha]] = defaultdict(list)
        for e in esperados:
            grupos[(e.codigo, e.periodo)].append(e)
        achados: list[Achado] = []
        for e in esperados:
            if e.valor is None:
                achados.append(self._sem_valor(e, status))
        tratados = {a.alvo for a in achados}
        for (_codigo, _periodo), membros in sorted(grupos.items()):
            validos = [m for m in membros if f"FatoFiscal:{m.id}" not in tratados]
            por_valor: list[list[_Linha]] = []
            for m in validos:
                grupo = next((g for g in por_valor if g[0].mesma_chave(m)), None)
                (grupo.append(m) if grupo is not None else por_valor.append([m]))
            for mesmas in por_valor:
                candidatos = [c for c in comprovantes if c.mesma_chave(mesmas[0])]
                sem, chute = _casar(mesmas, candidatos)
                achados += [self._pendente(x, tuple(tipos), status) for x in sem]
                achados += [self._inconclusivo(x, candidatos, status) for x in chute]
        return sorted(achados, key=lambda a: a.alvo)

    @staticmethod
    def _comum(linha: _Linha, status: tuple[StatusGrafo1, ...]) -> dict[str, Any]:
        documentos = (f"Documento:{linha.documento}",) if linha.documento else ()
        return {
            "verificacao": "V03",
            "alvo": f"FatoFiscal:{linha.id}",
            "documentos": documentos,
            "status_grafo1": status,
        }

    def _pendente(
        self, linha: _Linha, tipos: tuple[str, ...], status: tuple[StatusGrafo1, ...]
    ) -> Achado:
        return Achado(
            situacao="pendente",
            explicacao=(
                f"DARF da relação do e-CAC (código {linha.codigo}, período {linha.periodo})"
                " sem comprovante de arrecadação recebido com o mesmo código, período e valor."
            ),
            refs=tuple(f"TipoDocumento:{t}" for t in sorted(tipos)),
            **self._comum(linha, status),
        )

    def _inconclusivo(
        self, linha: _Linha, candidatos: list[_Linha], status: tuple[StatusGrafo1, ...]
    ) -> Achado:
        comum = self._comum(linha, status)
        docs = {f"Documento:{c.documento}" for c in candidatos if c.documento}
        comum["documentos"] = tuple(sorted({*comum["documentos"], *docs}))
        return Achado(
            situacao="inconclusivo",
            motivo=(
                "linhas iguais na relação, inclusive na data, para menos comprovantes: casar"
                " uma delas seria chute"
            ),
            explicacao=(
                f"DARF da relação do e-CAC (código {linha.codigo}, período {linha.periodo}):"
                " há comprovante com o mesmo código, período e valor, mas não dá para saber de"
                " qual linha ele é."
            ),
            refs=tuple(f"FatoFiscal:{c.id}" for c in candidatos),
            **comum,
        )

    def _sem_valor(self, linha: _Linha, status: tuple[StatusGrafo1, ...]) -> Achado:
        return Achado(
            situacao="inconclusivo",
            motivo="linha da relação sem valor total legível: não há como casar",
            explicacao=(
                f"DARF da relação do e-CAC (código {linha.codigo}, período {linha.periodo})"
                " sem valor total."
            ),
            **self._comum(linha, status),
        )


__all__ = ["CONSULTA", "RELACAO", "V03"]
