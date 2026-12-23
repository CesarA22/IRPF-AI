"""V03: DARFs sem comprovante (#132).

"Todo DARF da relação do e-CAC (códigos da V03) precisa de comprovante de arrecadação." O
contrato foi combinado com o Garimpo (ADR 0010):

- **Esperado:** cada linha da relação do e-CAC, um ``FatoFiscal`` do dossiê com
  ``fonte_dado = 'ecac'`` e natureza ``imposto_pago_darf``, de um código da V03 (os
  ``codigos_receita`` do nó ``Verificacao`` no Grafo 1, sem código fixo aqui).
- **Âncora do esperado:** o CONFRONTA da V03 para a relação do e-CAC e o próprio
  ``TipoDocumento`` dela. Rejeitado em qualquer um dos dois, a V03 não aponta nada; ausente
  conta como proposto (o motor sinaliza).
- **Recebido:** o ``FatoFiscal`` ``imposto_pago_darf`` do dossiê que é ``EXTRAIDO_DE`` um
  ``Documento`` de tipo que a V03 CONFRONTA, fora a relação (o DARF), e que não é do e-CAC
  (``coalesce(fonte_dado, 'declaracao') <> 'ecac'``: vale o sintético sem ``fonte_dado`` e o
  da ingestão com ``'documento'``).
- **Casamento, em código, um a um** dentro de código + período (AAAA-MM): linha e comprovante
  são compatíveis quando o valor total difere em até 1 centavo (``Decimal``). A data de
  pagamento trava antes o par que ela aponta de forma única (uma linha e um comprovante com
  a mesma data). No resto, pelo emparelhamento máximo:
  - linha emparelhada em TODO emparelhamento máximo: tem comprovante;
  - linha que não entra em nenhum: ``pendente``;
  - linha que entra só em alguns (depende de qual comprovante cobre qual linha): casar seria
    chute, ``inconclusivo``.
  Linha sem valor legível: ``inconclusivo``.

Um achado por linha esperada (o alvo é o fato do e-CAC), citando a relação e, no inconclusivo,
só os comprovantes que sobraram como candidatos.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, StatusGrafo1, registrar

RELACAO = "TD-RELACAO-DARFS"
NATUREZA = "imposto_pago_darf"
FONTE_ECAC = "ecac"
TOLERANCIA = Decimal("0.01")
PROPOSTO = "proposto"
REJEITADO = "rejeitado"

CONSULTA: LiteralString = """
MATCH (v:Verificacao:Normativo {codigo: 'V03'})
WHERE coalesce(v.status, 'proposto') <> 'rejeitado'
WITH v, [c IN coalesce(v.codigos_receita, []) | toString(c)] AS codigos,
  COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo {codigo: $relacao})
    RETURN [coalesce(c.status, 'proposto'), coalesce(td.status, 'proposto')] AS status
  } AS ancora,
  COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    WHERE td.codigo <> $relacao
      AND coalesce(c.status, 'proposto') <> 'rejeitado'
      AND coalesce(td.status, 'proposto') <> 'rejeitado'
    RETURN {tipo: td.codigo, status: [coalesce(c.status, 'proposto'),
                                      coalesce(td.status, 'proposto')]} AS confronta
  } AS confrontados
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN codigos, ancora, confrontados,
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

    def compativel(self, outra: _Linha) -> bool:
        return (
            self.valor is not None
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


def _status(listas: Iterable[list[str]]) -> tuple[StatusGrafo1, ...]:
    presentes = {s for lista in listas for s in lista}
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in presentes)


def _emparelhamento(
    linhas: list[_Linha], comprovantes: list[_Linha], *, sem: _Linha | None = None
) -> int:
    """Tamanho do emparelhamento máximo (linha → comprovante compatível), opcionalmente sem
    uma linha. Caminhos aumentantes; os grupos são pequenos (linhas de um código e período)."""
    dono: dict[int, int] = {}  # comprovante → linha

    def aumenta(i: int, vistos: set[int]) -> bool:
        for j, c in enumerate(comprovantes):
            if j in vistos or not linhas[i].compativel(c):
                continue
            vistos.add(j)
            if j not in dono or aumenta(dono[j], vistos):
                dono[j] = i
                return True
        return False

    return sum(1 for i, x in enumerate(linhas) if x is not sem and aumenta(i, set()))


@dataclass(frozen=True)
class _Resultado:
    pendentes: list[_Linha]
    ambiguas: list[tuple[_Linha, list[_Linha]]]  # (linha, comprovantes candidatos restantes)


def _casar(linhas: list[_Linha], comprovantes: list[_Linha]) -> _Resultado:
    """Casamento um a um num código e período. A data trava antes o par que aponta de forma
    única; no resto, a linha fica coberta se está em todo emparelhamento máximo, pendente se não
    está em nenhum e ambígua se só em alguns."""
    restantes = list(linhas)
    livres = list(comprovantes)
    for c in list(livres):
        mesma = [
            x for x in restantes if c.data is not None and x.data == c.data and x.compativel(c)
        ]
        rivais = [y for y in livres if y.data == c.data and mesma and mesma[0].compativel(y)]
        if len(mesma) == 1 and len(rivais) == 1:
            restantes.remove(mesma[0])
            livres.remove(c)
    maximo = _emparelhamento(restantes, livres)
    pendentes: list[_Linha] = []
    ambiguas: list[tuple[_Linha, list[_Linha]]] = []
    for x in restantes:
        candidatos = [c for c in livres if x.compativel(c)]
        if not candidatos:
            pendentes.append(x)
            continue
        if _emparelhamento(restantes, livres, sem=x) < maximo:
            continue  # está em todo emparelhamento máximo: coberta
        # pode ficar de fora; entra em algum? (com um candidato, o resto ainda dá o máximo)
        entra = any(
            1
            + _emparelhamento(
                [y for y in restantes if y is not x], [d for d in livres if d is not c]
            )
            == maximo
            for c in candidatos
        )
        if entra:
            ambiguas.append((x, candidatos))
        else:
            pendentes.append(x)
    return _Resultado(pendentes, ambiguas)


@registrar
class V03:
    codigo: ClassVar[str] = "V03"
    versao: ClassVar[str] = "v03-0.2"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {"dossie": dossie, "relacao": RELACAO, "natureza": NATUREZA, "ecac": FONTE_ECAC},
            timeout_s=10.0,
        )
        if not linhas:
            return []  # V03 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        r = linhas[0]
        ancora = [list(s) for s in r["ancora"]] or [[PROPOSTO]]  # ausente: proposto
        if any(REJEITADO in s for s in ancora):
            return []  # a relação do e-CAC não sustenta o esperado: nada vira pendência
        tipos = {c["tipo"]: c["status"] for c in r["confrontados"]}
        if not tipos:
            return []  # sem tipo de comprovante aprovado ou proposto no CONFRONTA
        codigos = {str(c) for c in r["codigos"]}
        esperados = [_linha(e, e["relacao"]) for e in r["esperados"] if str(e["codigo"]) in codigos]
        comprovantes = [
            _linha(c, c["hash"])
            for c in r["recebidos"]
            if c["tipo"] in tipos and _valor(c["valor"]) is not None
        ]
        status = _status([*ancora, *tipos.values()])
        achados: list[Achado] = [self._sem_valor(e, status) for e in esperados if e.valor is None]
        grupos: dict[tuple[str, str], list[_Linha]] = defaultdict(list)
        for e in esperados:
            if e.valor is not None:
                grupos[(e.codigo, e.periodo)].append(e)
        for (codigo, periodo), membros in sorted(grupos.items()):
            candidatos = [c for c in comprovantes if (c.codigo, c.periodo) == (codigo, periodo)]
            resultado = _casar(membros, candidatos)
            achados += [self._pendente(x, tuple(tipos), status) for x in resultado.pendentes]
            achados += [self._inconclusivo(x, cs, status) for x, cs in resultado.ambiguas]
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
                "comprovantes compatíveis não bastam para todas as linhas e nada decide qual"
                " linha cada um cobre: casar seria chute"
            ),
            explicacao=(
                f"DARF da relação do e-CAC (código {linha.codigo}, período {linha.periodo}):"
                " há comprovante compatível em código, período e valor, mas não dá para saber"
                " de qual linha ele é."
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
