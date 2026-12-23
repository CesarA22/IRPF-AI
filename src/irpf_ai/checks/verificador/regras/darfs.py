"""Casamento DARF da relação do e-CAC contra o comprovante (#132), COMUM à V03 e à V10.

O critério é o da V03 (combinado com o Maestro), sem mudança:

- **Estágio 1**, por código + período (AAAA-MM): linha e comprovante são compatíveis quando o
  valor total difere em até 1 centavo (``Decimal``). É um EMPARELHAMENTO MÁXIMO exato:
  primeiro a maior cobertura; entre as soluções de cobertura máxima, a menor soma das
  distâncias entre as datas de pagamento desempata. Linha coberta em todas as soluções
  ótimas: ``coberta``; em nenhuma: pendente; só em algumas: ``ambigua``. Acima de ``LIMITE``,
  a data não desempata e vale só a cobertura máxima.
- **Estágio 2 (REDARF):** o mesmo pagamento com outro código ou período na relação do e-CAC
  (o REDARF altera o DARF depois de pago). Uma linha pendente no estágio 1 casa com um
  comprovante que sobrou em TODAS as soluções ótimas quando os dois têm o mesmo valor (±0,01),
  a mesma data de pagamento e, quando os dois o trazem, o mesmo número do documento. Um
  candidato só, nos dois sentidos: ``redarf`` (é da V10, não da V03); mais de um: ``ambigua``;
  nenhum: ``pendente``.

As duas regras leem o casamento daqui, sem refazê-lo: nenhum alvo cai nas duas (a linha sem
comprovante é da V03; a coberta ou REDARF, da V10).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, LiteralString

from irpf_ai.checks.verificador.contrato import StatusGrafo1

TOLERANCIA = Decimal("0.01")
CENTAVO = Decimal("0.01")
LIMITE = 8  # linhas ou comprovantes por chave para a enumeração exata das soluções ótimas
_SEM_DATA = 10**6  # distância de quem não tem data: não prefere ninguém

# As linhas da relação do e-CAC (o esperado) e os comprovantes (o recebido) do dossiê ``d``,
# com ``$natureza`` e ``$ecac``: os mesmos dados para a V03 e a V10 (nunca duas leituras).
DARFS_DO_DOSSIE: LiteralString = """
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {natureza: $natureza, fonte_dado: $ecac})
    OPTIONAL MATCH (f)-[:EXTRAIDO_DE]->(rel:Documento)
    RETURN {id: f.id, codigo: toString(f.codigo), periodo: f.periodo, valor: toString(f.valor),
            data: toString(f.data_pagamento), numero: f.numero_documento,
            relacao: rel.hash} AS linha ORDER BY linha.id
  } AS esperados,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {natureza: $natureza})-[:EXTRAIDO_DE]->(doc:Documento)
          -[:INTEGRA]->(d)
    WHERE coalesce(f.fonte_dado, 'declaracao') <> $ecac
    RETURN {id: f.id, codigo: toString(f.codigo), periodo: f.periodo, valor: toString(f.valor),
            data: toString(f.data_pagamento), vencimento: toString(f.data_vencimento),
            numero: f.numero_documento, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido),
            hash: doc.hash}
      AS comprovante ORDER BY comprovante.id
  } AS recebidos
"""


# A consulta comum da V03 e da V10 (``$verificacao``): a âncora (o CONFRONTA para a relação do
# e-CAC e o tipo dela), os tipos de comprovante que a verificação CONFRONTA, os códigos da
# verificação (a V10 não tem) e os DARFs do dossiê.
CONSULTA_DARFS: LiteralString = (
    """
MATCH (v:Verificacao:Normativo {codigo: $verificacao})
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
"""
    + DARFS_DO_DOSSIE
)


def status_dos(listas: Iterable[list[str]]) -> tuple[StatusGrafo1, ...]:
    presentes = {s for lista in listas for s in lista}
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in presentes)


@dataclass(frozen=True)
class Linha:
    id: str
    codigo: str
    periodo: str
    valor: Decimal | None
    data: str | None  # AAAA-MM-DD
    documento: str | None  # hash do documento de onde a linha saiu
    numero: str | None = None  # número do documento de arrecadação, quando lido
    vencimento: str | None = None  # AAAA-MM-DD (só o comprovante traz)

    def compativel(self, outra: Linha) -> bool:
        return (
            self.valor is not None
            and outra.valor is not None
            and abs(self.valor - outra.valor) <= TOLERANCIA
        )


def valor(bruto: Any) -> Decimal | None:
    try:
        return Decimal(str(bruto)).quantize(CENTAVO) if bruto is not None else None
    except InvalidOperation:
        return None


def _data(bruto: Any) -> str | None:
    return str(bruto)[:10] if bruto not in (None, "null") else None


def linha(r: Any, documento: str | None) -> Linha:
    return Linha(
        id=str(r["id"]),
        codigo=str(r["codigo"]),
        periodo=str(r["periodo"]),
        valor=valor(r["valor"]),
        data=_data(r["data"]),
        documento=documento,
        numero=_texto(r.get("numero")),
        vencimento=_data(r.get("vencimento")),
    )


def _texto(bruto: Any) -> str | None:
    return str(bruto) if bruto not in (None, "", "null") else None


def _emparelhamento(
    linhas: list[Linha], comprovantes: list[Linha], *, sem: Linha | None = None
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
    pendentes: list[Linha]
    ambiguas: list[tuple[Linha, list[Linha]]]  # (linha, comprovantes candidatos restantes)
    cobertas: list[tuple[Linha, list[Linha]]]  # (linha, comprovantes que a cobrem)


def _distancia(a: Linha, b: Linha) -> int:
    if a.data is None or b.data is None:
        return _SEM_DATA
    try:
        return abs((date.fromisoformat(a.data) - date.fromisoformat(b.data)).days)
    except ValueError:
        return _SEM_DATA


def _otimos(linhas: list[Linha], comprovantes: list[Linha]) -> list[dict[int, int]]:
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


def _casar(linhas: list[Linha], comprovantes: list[Linha]) -> _Resultado:
    """Casamento um a um num código e período, pelo emparelhamento máximo exato (cobertura
    primeiro, data só como desempate). Classifica cada linha pelas soluções ótimas."""
    if len(linhas) > LIMITE or len(comprovantes) > LIMITE:
        return _casar_sem_data(linhas, comprovantes)
    otimos = _otimos(linhas, comprovantes)
    pendentes: list[Linha] = []
    ambiguas: list[tuple[Linha, list[Linha]]] = []
    cobertas: list[tuple[Linha, list[Linha]]] = []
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


def _casar_sem_data(linhas: list[Linha], comprovantes: list[Linha]) -> _Resultado:
    """Acima do LIMITE: só a cobertura máxima, sem a data (coberta em todo emparelhamento
    máximo; pendente se em nenhum; ambígua se só em alguns)."""
    maximo = _emparelhamento(linhas, comprovantes)
    pendentes: list[Linha] = []
    ambiguas: list[tuple[Linha, list[Linha]]] = []
    cobertas: list[tuple[Linha, list[Linha]]] = []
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


Desfecho = Literal["coberta", "pendente", "ambigua", "sem_valor", "redarf"]


@dataclass(frozen=True)
class Casado:
    """O desfecho de uma linha da relação: ``coberta`` (com os comprovantes que a cobrem nas
    soluções ótimas), ``redarf`` (o comprovante do mesmo pagamento, com outro código ou
    período), ``ambigua`` (os candidatos), ``pendente`` ou ``sem_valor``."""

    linha: Linha
    desfecho: Desfecho
    comprovantes: tuple[Linha, ...] = ()


def _mesmo_pagamento(p: Linha, c: Linha) -> bool:
    return (
        p.compativel(c)
        and p.data is not None
        and p.data == c.data
        and (p.numero is None or c.numero is None or p.numero == c.numero)
        and (p.codigo, p.periodo) != (c.codigo, c.periodo)
    )


def casar(linhas: list[Linha], comprovantes: list[Linha]) -> list[Casado]:
    """O casamento de TODAS as linhas da relação: estágio 1 por código e período, estágio 2
    (REDARF) entre as pendentes e os comprovantes que sobraram em todas as soluções ótimas."""
    saida = [Casado(x, "sem_valor") for x in linhas if x.valor is None]
    grupos: dict[tuple[str, str], list[Linha]] = {}
    for x in linhas:
        if x.valor is not None:
            grupos.setdefault((x.codigo, x.periodo), []).append(x)
    usados: set[int] = set()  # índices dos comprovantes em alguma solução ótima
    pendentes: list[Linha] = []
    for (codigo, periodo), membros in sorted(grupos.items()):
        indices = [
            j for j, c in enumerate(comprovantes) if (c.codigo, c.periodo) == (codigo, periodo)
        ]
        resultado = _casar(membros, [comprovantes[j] for j in indices])
        por_id = {id(comprovantes[j]): j for j in indices}
        for x, cs in resultado.cobertas:
            saida.append(Casado(x, "coberta", tuple(cs)))
            usados |= {por_id[id(c)] for c in cs}
        for x, cs in resultado.ambiguas:
            saida.append(Casado(x, "ambigua", tuple(cs)))
            usados |= {por_id[id(c)] for c in cs}
        pendentes += resultado.pendentes
    livres = [j for j, c in enumerate(comprovantes) if j not in usados and c.valor is not None]
    candidatos = {
        id(p): [j for j in livres if _mesmo_pagamento(p, comprovantes[j])] for p in pendentes
    }
    for p in pendentes:
        js = candidatos[id(p)]
        if not js:
            saida.append(Casado(p, "pendente"))
        elif len(js) == 1 and sum(js[0] in candidatos[id(q)] for q in pendentes) == 1:
            saida.append(Casado(p, "redarf", (comprovantes[js[0]],)))
        else:
            saida.append(Casado(p, "ambigua", tuple(comprovantes[j] for j in js)))
    return sorted(saida, key=lambda c: c.linha.id)
