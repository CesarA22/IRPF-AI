"""V05: ganho de capital ou renda variável sem apuração (#132).

"Todo DARF de ganho de capital ou renda variável (4600, 6015) precisa do demonstrativo ou
arquivo do GCAP correspondente." Os códigos vêm do nó ``Verificacao`` (``codigos_receita``) e
os tipos exigidos, do CONFRONTA dela; fixo no código, só o papel de cada tipo. Um achado por
fato (o alvo), com todos os grupos que faltam:

- **Ganho de capital** (``FatoFiscal`` ``ganho_capital``): o demonstrativo do GCAP; com imposto
  devido (``imposto`` > 0), também o DARF.
- **DARF 4600** (``imposto_pago_darf``): o demonstrativo do GCAP.
- **DARF 6015** (renda variável): a nota de corretagem ou o demonstrativo do GCAP.

**Grupo atendido:** um documento de um tipo do grupo de onde o fato saiu (``EXTRAIDO_DE``, e
que ``INTEGRA`` o dossiê). O ganho e o DARF 4600 do mesmo dossiê CORRESPONDEM quando o imposto
do ganho é o valor do DARF (``Decimal``, ±0,01): o GCAP do ganho atende o DARF, e o DARF (com
o comprovante TD-DARF) atende o ganho. Um DARF de outro código nunca atende o ganho.

**Inconclusivo:** nada atende, mas há no dossiê (do ano-calendário dele, ou sem ano) um
documento do tipo solto (nenhum fato saiu dele) ou de uma contraparte que não corresponde
(o ganho do DARF 4600, ou o DARF 4600 do ganho): pode ser deste fato, e ligar seria chute.
**Pendente:** nenhum documento do tipo; havendo um grupo pendente e outro inconclusivo, o
achado é ``pendente`` e cita os dois.

Fora: as linhas da relação do e-CAC (``fonte_dado = 'ecac'``, o esperado da V03 e da V10) e os
documentos de outro ano (a V11 aponta o período). Tipo sem CONFRONTA (ou rejeitado) não é
cobrado; o status dos tipos citados vai em ``status_grafo1`` (o motor sinaliza o proposto).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, StatusGrafo1, registrar

GCAP = "TD-DEMONSTRATIVO-GCAP"
NOTA = "TD-NOTA-CORRETAGEM"
DARF = "TD-DARF"
GANHO = "ganho_capital"
NATUREZA_DARF = "imposto_pago_darf"
CODIGO_GANHO = "4600"
CODIGO_RENDA_VARIAVEL = "6015"
TOLERANCIA = Decimal("0.01")
MOTIVO = (
    "há documento do tipo exigido no dossiê que pode ser deste fato, mas ele não está ligado"
    " ao fato: ligar seria chute"
)

CONSULTA: LiteralString = """
MATCH (v:Verificacao:Normativo {codigo: 'V05'})
WHERE coalesce(v.status, 'proposto') <> 'rejeitado'
WITH v, [c IN coalesce(v.codigos_receita, []) | toString(c)] AS codigos,
  COLLECT {
    MATCH (v)-[c:CONFRONTA]->(td:TipoDocumento:Normativo)
    WHERE coalesce(c.status, 'proposto') <> 'rejeitado'
      AND coalesce(td.status, 'proposto') <> 'rejeitado'
    RETURN {tipo: td.codigo, status: [coalesce(c.status, 'proposto'),
                                      coalesce(td.status, 'proposto')]} AS x
  } AS tipos
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN codigos, tipos,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal)
    WHERE coalesce(f.fonte_dado, 'declaracao') <> $ecac
      AND (f.natureza = $ganho OR (f.natureza = $darf AND toString(f.codigo) IN codigos))
    RETURN {id: f.id, natureza: f.natureza, codigo: toString(f.codigo),
            imposto: toString(f.imposto), valor: toString(f.valor),
            proprios: COLLECT {
              MATCH (f)-[:EXTRAIDO_DE]->(doc:Documento)-[:INTEGRA]->(d)
              WITH DISTINCT doc
              RETURN {hash: doc.hash, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido)} AS x
                ORDER BY x.hash
            }} AS fato ORDER BY fato.id
  } AS fatos,
  COLLECT {
    MATCH (doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) IN $tipos_apoio
      AND (doc.ano_calendario IS NULL OR doc.ano_calendario = d.ano_calendario)
    WITH DISTINCT doc, d
    RETURN {hash: doc.hash, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido),
            donos: COLLECT {
              MATCH (d)-[:CONTEM]->(o:FatoFiscal)-[:EXTRAIDO_DE]->(doc)
              RETURN DISTINCT o.id AS o ORDER BY o
            }} AS x ORDER BY x.hash
  } AS documentos
"""


@dataclass(frozen=True)
class _Fato:
    id: str
    natureza: str
    codigo: str | None
    imposto: Decimal | None
    valor: Decimal | None
    proprios: tuple[tuple[str, str], ...]  # (hash, tipo) dos documentos de onde saiu

    @property
    def ganho(self) -> bool:
        return self.natureza == GANHO

    @property
    def darf_ganho(self) -> bool:
        return self.natureza == NATUREZA_DARF and self.codigo == CODIGO_GANHO

    def tem(self, tipos: Sequence[str]) -> bool:
        return any(t in tipos for _, t in self.proprios)


def _decimal(bruto: Any) -> Decimal | None:
    if bruto is None or str(bruto) in ("", "null"):
        return None
    try:
        return Decimal(str(bruto))
    except InvalidOperation:
        return None


def _correspondem(ganho: _Fato, darf: _Fato) -> bool:
    """O ganho e o DARF 4600 são do mesmo imposto: o valor do DARF é o imposto do ganho."""
    if ganho.imposto is None or darf.valor is None or ganho.imposto <= 0:
        return False
    return abs(ganho.imposto - darf.valor) <= TOLERANCIA


def _grupos(f: _Fato) -> list[tuple[str, ...]]:
    """Os grupos exigidos pelo fato; cada grupo é atendido por QUALQUER um dos tipos."""
    if f.ganho:
        return [(GCAP,), (DARF,)] if f.imposto is not None and f.imposto > 0 else [(GCAP,)]
    if f.codigo == CODIGO_GANHO:
        return [(GCAP,)]
    if f.codigo == CODIGO_RENDA_VARIAVEL:
        return [(NOTA, GCAP)]
    return []


def _contrapartes(f: _Fato, fatos: Sequence[_Fato]) -> list[_Fato]:
    """Do ganho, os DARFs 4600; do DARF 4600, os ganhos. Os outros fatos não se atendem."""
    if f.ganho:
        return [x for x in fatos if x.darf_ganho]
    if f.darf_ganho:
        return [x for x in fatos if x.ganho]
    return []


def _atendido_pela_contraparte(f: _Fato, x: _Fato, cobrados: Sequence[str]) -> bool:
    par = (f, x) if f.ganho else (x, f)
    return _correspondem(*par) and x.tem(cobrados)


def _status(tipos: Mapping[str, Sequence[str]], usados: set[str]) -> tuple[StatusGrafo1, ...]:
    """Do CONFRONTA e do TipoDocumento citados: aprovado só se os dois o são."""
    vistos: set[StatusGrafo1] = {
        "aprovado" if all(s == "aprovado" for s in tipos[t]) else "proposto" for t in usados
    }
    return tuple(sorted(vistos))


def _fato(f: Mapping[str, Any]) -> _Fato:
    codigo = f["codigo"]
    return _Fato(
        id=f["id"],
        natureza=f["natureza"],
        codigo=None if codigo is None or codigo == "null" else str(codigo),
        imposto=_decimal(f["imposto"]),
        valor=_decimal(f["valor"]),
        proprios=tuple((x["hash"], x["tipo"]) for x in f["proprios"]),
    )


def _avaliar(r: Mapping[str, Any]) -> list[Achado]:
    tipos: dict[str, Sequence[str]] = {x["tipo"]: x["status"] for x in r["tipos"]}
    fatos = [_fato(f) for f in r["fatos"]]
    por_id = {f.id: f for f in fatos}
    achados: list[Achado] = []
    for f in fatos:
        contrapartes = _contrapartes(f, fatos)
        proprios = {h for h, _ in f.proprios}
        faltam: list[tuple[str, ...]] = []
        duvidas: list[tuple[str, ...]] = []
        candidatos: set[str] = set()
        for grupo in _grupos(f):
            cobrados = tuple(t for t in grupo if t in tipos)  # sem CONFRONTA: não é cobrado
            if not cobrados or f.tem(cobrados):
                continue
            if any(_atendido_pela_contraparte(f, x, cobrados) for x in contrapartes):
                continue
            soltos = {
                doc["hash"]
                for doc in r["documentos"]
                if doc["tipo"] in cobrados
                and doc["hash"] not in proprios
                and (not doc["donos"] or any(por_id.get(o) in contrapartes for o in doc["donos"]))
            }
            if soltos:
                duvidas.append(cobrados)
                candidatos |= soltos
            else:
                faltam.append(cobrados)
        if not faltam and not duvidas:
            continue
        partes = []
        if faltam:
            partes.append("falta " + "; ".join(" ou ".join(g) for g in faltam))
        if duvidas:
            partes.append(
                "há no dossiê documento de "
                + "; ".join(" ou ".join(g) for g in duvidas)
                + " que pode ser deste fato, mas não está ligado a ele"
            )
        rotulo = "do ganho de capital" if f.ganho else f"do DARF de código {f.codigo}"
        usados = {t for g in (*faltam, *duvidas) for t in g}
        achados.append(
            Achado(
                verificacao="V05",
                alvo=f"FatoFiscal:{f.id}",
                situacao="pendente" if faltam else "inconclusivo",
                motivo=None if faltam else MOTIVO,
                explicacao=f"Apuração {rotulo}: " + "; ".join(partes) + ".",
                documentos=tuple(f"Documento:{h}" for h in sorted(proprios | candidatos)),
                refs=tuple(f"TipoDocumento:{t}" for t in sorted(usados)),
                status_grafo1=_status(tipos, usados),
            )
        )
    return achados


@registrar
class V05:
    codigo: ClassVar[str] = "V05"
    versao: ClassVar[str] = "v05-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA,
            {
                "dossie": dossie,
                "ganho": GANHO,
                "darf": NATUREZA_DARF,
                "ecac": "ecac",
                "tipos_apoio": [GCAP, NOTA, DARF],
            },
            timeout_s=10.0,
        )
        if not linhas:
            return []  # V05 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        return _avaliar(linhas[0])


__all__ = ["CONSULTA", "MOTIVO", "V05"]
