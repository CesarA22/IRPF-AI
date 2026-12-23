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
  são compatíveis quando o valor total difere em até 1 centavo (``Decimal``, quantizado em
  0,01). O casamento é um EMPARELHAMENTO MÁXIMO exato (critério do Maestro): primeiro a maior
  cobertura; só entre as soluções de cobertura máxima, a menor soma das distâncias entre as
  datas de pagamento desempata. Entre as soluções ótimas:
  - linha coberta em todas: tem comprovante;
  - linha coberta em nenhuma: ``pendente``;
  - linha coberta só em algumas (a escolha do comprovante não é decidida): ``inconclusivo``.
  Acima de ``LIMITE`` linhas ou comprovantes numa chave, a data não desempata (a enumeração é
  exata só até ali) e vale só a cobertura máxima. Linha sem valor legível: ``inconclusivo``.

Um achado por linha esperada (o alvo é o fato do e-CAC), citando a relação e, no inconclusivo,
só os comprovantes que sobraram como candidatos.

``conferir`` devolve o desfecho do casamento POR LINHA (coberta, com os comprovantes que a
cobrem; pendente; ambígua; sem valor; fora dos códigos da V03), ou ``None`` quando a V03 não
avalia o dossiê. Os achados saem daí, e o checklist do Orquestrador (#169) usa o mesmo
resultado, sem refazer o casamento: ausência de achado não basta para dizer que veio.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, Literal, LiteralString

from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, StatusGrafo1, registrar

RELACAO = "TD-RELACAO-DARFS"
NATUREZA = "imposto_pago_darf"
FONTE_ECAC = "ecac"
TOLERANCIA = Decimal("0.01")
CENTAVO = Decimal("0.01")
LIMITE = 8  # linhas ou comprovantes por chave para a enumeração exata das soluções ótimas
_SEM_DATA = 10**6  # distância de quem não tem data: não prefere ninguém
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
RETURN codigos, ancora, confrontados, coalesce(v.status, 'proposto') AS status_verificacao,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {natureza: $natureza, fonte_dado: $ecac})
    OPTIONAL MATCH (f)-[:EXTRAIDO_DE]->(rel:Documento)
    RETURN {id: f.id, codigo: toString(f.codigo), periodo: f.periodo, valor: toString(f.valor),
            data: toString(f.data_pagamento), relacao: rel.hash} AS linha ORDER BY linha.id
  } AS esperados,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {natureza: $natureza})-[:EXTRAIDO_DE]->(doc:Documento)
          -[:INTEGRA]->(d)
    WHERE coalesce(f.fonte_dado, 'declaracao') <> $ecac
    RETURN {id: f.id, codigo: toString(f.codigo), periodo: f.periodo, valor: toString(f.valor),
            data: toString(f.data_pagamento), tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido),
            hash: doc.hash}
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
        return Decimal(str(bruto)).quantize(CENTAVO) if bruto is not None else None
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
    cobertas: list[tuple[_Linha, list[_Linha]]]  # (linha, comprovantes que a cobrem)


Desfecho = Literal["coberta", "pendente", "ambigua", "sem_valor", "fora_da_v03"]


@dataclass(frozen=True)
class Conferencia:
    """O desfecho do casamento de uma linha da relação do e-CAC."""

    linha: _Linha
    desfecho: Desfecho
    # coberta: os comprovantes que a cobrem nas soluções ótimas; ambígua: os candidatos
    comprovantes: tuple[_Linha, ...] = ()

    @property
    def alvo(self) -> str:
        return f"FatoFiscal:{self.linha.id}"

    @property
    def documentos(self) -> tuple[str, ...]:
        """A relação do e-CAC e os comprovantes citados, como ``Documento:<hash>``."""
        hashes = {self.linha.documento, *(c.documento for c in self.comprovantes)}
        return tuple(sorted(f"Documento:{h}" for h in hashes if h))


@dataclass(frozen=True)
class Avaliacao:
    """O que a V03 conferiu num dossiê: uma conferência por linha da relação do e-CAC."""

    status_verificacao: StatusGrafo1
    status: tuple[StatusGrafo1, ...]  # da âncora e dos tipos confrontados (o motor junta a V03)
    tipos: tuple[str, ...]  # TipoDocumento de comprovante que a V03 CONFRONTA
    linhas: tuple[Conferencia, ...]

    def por_alvo(self) -> dict[str, Conferencia]:
        return {c.alvo: c for c in self.linhas}


def _distancia(a: _Linha, b: _Linha) -> int:
    if a.data is None or b.data is None:
        return _SEM_DATA
    try:
        return abs((date.fromisoformat(a.data) - date.fromisoformat(b.data)).days)
    except ValueError:
        return _SEM_DATA


def _otimos(linhas: list[_Linha], comprovantes: list[_Linha]) -> list[dict[int, int]]:
    """Todas as soluções ótimas (linha → comprovante): maior cobertura e, entre elas, menor soma
    das distâncias de data. Enumeração exata com poda (os conjuntos por chave são pequenos)."""
    melhor: list[tuple[int, int]] = [(-1, 0)]  # (cobertura, -custo)
    otimos: list[dict[int, int]] = []

    def busca(i: int, usados: frozenset[int], par: dict[int, int], custo: int) -> None:
        if len(par) + (len(linhas) - i) < melhor[0][0]:
            return  # nem cobrindo todas as que faltam chega na melhor cobertura
        if i == len(linhas):
            chave = (len(par), -custo)
            if chave > melhor[0]:
                melhor[0] = chave
                otimos.clear()
            if chave == melhor[0]:
                otimos.append(dict(par))
            return
        for j, c in enumerate(comprovantes):
            if j not in usados and linhas[i].compativel(c):
                busca(i + 1, usados | {j}, {**par, i: j}, custo + _distancia(linhas[i], c))
        busca(i + 1, usados, par, custo)  # a linha i sem comprovante

    busca(0, frozenset(), {}, 0)
    return otimos


def _casar(linhas: list[_Linha], comprovantes: list[_Linha]) -> _Resultado:
    """Casamento um a um num código e período, pelo emparelhamento máximo exato (cobertura
    primeiro, data só como desempate). Classifica cada linha pelas soluções ótimas."""
    if len(linhas) > LIMITE or len(comprovantes) > LIMITE:
        return _casar_sem_data(linhas, comprovantes)
    otimos = _otimos(linhas, comprovantes)
    pendentes: list[_Linha] = []
    ambiguas: list[tuple[_Linha, list[_Linha]]] = []
    cobertas: list[tuple[_Linha, list[_Linha]]] = []
    for i, x in enumerate(linhas):
        com_ela = [m for m in otimos if i in m]
        if not com_ela:
            pendentes.append(x)
            continue
        usados = [comprovantes[j] for j in sorted({m[i] for m in com_ela})]
        if len(com_ela) == len(otimos):
            cobertas.append((x, usados))  # coberta em todas as soluções ótimas
        else:
            ambiguas.append((x, usados))
    return _Resultado(pendentes, ambiguas, cobertas)


def _casar_sem_data(linhas: list[_Linha], comprovantes: list[_Linha]) -> _Resultado:
    """Acima do LIMITE: só a cobertura máxima, sem a data (coberta em todo emparelhamento
    máximo; pendente se em nenhum; ambígua se só em alguns)."""
    maximo = _emparelhamento(linhas, comprovantes)
    pendentes: list[_Linha] = []
    ambiguas: list[tuple[_Linha, list[_Linha]]] = []
    cobertas: list[tuple[_Linha, list[_Linha]]] = []
    for x in linhas:
        candidatos = [c for c in comprovantes if x.compativel(c)]
        outras = [y for y in linhas if y is not x]
        usaveis = [
            c
            for c in candidatos
            if 1 + _emparelhamento(outras, [d for d in comprovantes if d is not c]) == maximo
        ]
        if not usaveis:
            pendentes.append(x)
        elif _emparelhamento(linhas, comprovantes, sem=x) < maximo:
            cobertas.append((x, usaveis))  # coberta em todo emparelhamento máximo
        else:
            ambiguas.append((x, usaveis))
    return _Resultado(pendentes, ambiguas, cobertas)


async def conferir(leitor: LeitorGrafo, dossie: str) -> Avaliacao | None:
    """O casamento da V03 linha a linha. ``None`` quando a V03 não avalia o dossiê: rejeitada
    ou ausente no Grafo 1, âncora rejeitada, sem tipo de comprovante no CONFRONTA (ou dossiê
    inexistente)."""
    linhas = await leitor.read(
        CONSULTA,
        {"dossie": dossie, "relacao": RELACAO, "natureza": NATUREZA, "ecac": FONTE_ECAC},
        timeout_s=10.0,
    )
    if not linhas:
        return None
    r = linhas[0]
    ancora = [list(s) for s in r["ancora"]] or [[PROPOSTO]]  # ausente: proposto
    if any(REJEITADO in s for s in ancora):
        return None  # a relação do e-CAC não sustenta o esperado: nada vira pendência
    tipos = {c["tipo"]: c["status"] for c in r["confrontados"]}
    if not tipos:
        return None  # sem tipo de comprovante aprovado ou proposto no CONFRONTA
    codigos = {str(c) for c in r["codigos"]}
    todas = [_linha(e, e["relacao"]) for e in r["esperados"]]
    esperados = [e for e in todas if e.codigo in codigos]
    comprovantes = [
        _linha(c, c["hash"])
        for c in r["recebidos"]
        if c["tipo"] in tipos and _valor(c["valor"]) is not None
    ]
    saida = [Conferencia(e, "fora_da_v03") for e in todas if e.codigo not in codigos]
    saida += [Conferencia(e, "sem_valor") for e in esperados if e.valor is None]
    grupos: dict[tuple[str, str], list[_Linha]] = defaultdict(list)
    for e in esperados:
        if e.valor is not None:
            grupos[(e.codigo, e.periodo)].append(e)
    for (codigo, periodo), membros in sorted(grupos.items()):
        candidatos = [c for c in comprovantes if (c.codigo, c.periodo) == (codigo, periodo)]
        resultado = _casar(membros, candidatos)
        saida += [Conferencia(x, "pendente") for x in resultado.pendentes]
        saida += [Conferencia(x, "ambigua", tuple(cs)) for x, cs in resultado.ambiguas]
        saida += [Conferencia(x, "coberta", tuple(cs)) for x, cs in resultado.cobertas]
    bruto = str(r["status_verificacao"])
    status_v: StatusGrafo1 = "aprovado" if bruto == "aprovado" else "proposto"
    return Avaliacao(
        status_verificacao=status_v,
        status=_status([*ancora, *tipos.values()]),
        tipos=tuple(sorted(tipos)),
        linhas=tuple(sorted(saida, key=lambda c: c.alvo)),
    )


@registrar
class V03:
    codigo: ClassVar[str] = "V03"
    versao: ClassVar[str] = "v03-0.3"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        avaliacao = await conferir(leitor, dossie)
        if avaliacao is None:
            return []
        status = avaliacao.status
        achados: list[Achado] = []
        for c in avaliacao.linhas:
            if c.desfecho == "pendente":
                achados.append(self._pendente(c.linha, avaliacao.tipos, status))
            elif c.desfecho == "ambigua":
                achados.append(self._inconclusivo(c.linha, list(c.comprovantes), status))
            elif c.desfecho == "sem_valor":
                achados.append(self._sem_valor(c.linha, status))
        return achados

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


__all__ = ["CONSULTA", "RELACAO", "V03", "Avaliacao", "Conferencia", "Desfecho", "conferir"]
