"""V05: ganho de capital ou renda variável sem apuração (#132).

"Todo DARF de ganho de capital ou renda variável (4600, 6015) precisa do demonstrativo ou
arquivo do GCAP correspondente." Os códigos vêm do nó ``Verificacao`` (``codigos_receita``) e
os tipos exigidos, do CONFRONTA dela; fixo no código, só o papel de cada tipo. Um achado por
fato (o alvo), com todos os grupos que faltam:

- **Ganho de capital** (``FatoFiscal`` ``ganho_capital``): o demonstrativo do GCAP; com imposto
  devido (``imposto`` > 0), também o DARF.
- **DARF 4600** (``imposto_pago_darf``): o demonstrativo do GCAP.
- **DARF 6015** (renda variável): a nota de corretagem ou o demonstrativo do GCAP.

O DARF só é avaliado com o CONFRONTA da V05 com o TD-DARF (o tipo de onde ele vem): o achado
dele cita o TD-DARF e leva o status do vínculo e do tipo. Sem esse CONFRONTA (ou rejeitado), o
DARF não é cobrado; o GCAP do ganho continua.

**Documento elegível:** do ano-calendário do dossiê, ou sem ano. O de outro ano não vale para o
fato (nem pela contraparte) e não é candidato.

**Grupo atendido:** um documento elegível do grupo de onde o fato saiu (``EXTRAIDO_DE``, e que
``INTEGRA`` o dossiê), ou o da contraparte que CORRESPONDE com certeza. O ganho e o DARF 4600
são compatíveis quando o valor do DARF é o imposto do ganho (``Decimal``, ±0,01) e os períodos
(``AAAA-MM``) não são conhecidos e diferentes; correspondem com certeza quando o par é o único
compatível nos dois sentidos. Um DARF de outro código nunca atende o ganho.

**Inconclusivo:** nada atende, mas (a) mais de um par compatível tem o documento (um pagamento
para dois ganhos, por exemplo): casar seria chute; ou (b) há documento elegível do tipo solto
(nenhum fato saiu dele) ou de uma contraparte de período compatível. **Pendente:** nada disso;
havendo um grupo pendente e outro inconclusivo, o achado é ``pendente`` e cita os dois.

Fora: as linhas da relação do e-CAC (``fonte_dado = 'ecac'``, o esperado da V03 e da V10).
Tipo sem CONFRONTA (ou rejeitado) não é cobrado; o status dos tipos citados vai em
``status_grafo1`` (o motor sinaliza o proposto).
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
MOTIVO_AMBIGUO = (
    "mais de um ganho de capital e DARF 4600 de mesmo valor e período compatível: casar seria chute"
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
RETURN codigos, tipos, d.ano_calendario AS ano,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal)
    WHERE coalesce(f.fonte_dado, 'declaracao') <> $ecac
      AND (f.natureza = $ganho OR (f.natureza = $darf AND toString(f.codigo) IN codigos))
    RETURN {id: f.id, natureza: f.natureza, codigo: toString(f.codigo),
            imposto: toString(f.imposto), valor: toString(f.valor), periodo: f.periodo,
            proprios: COLLECT {
              MATCH (f)-[:EXTRAIDO_DE]->(doc:Documento)-[:INTEGRA]->(d)
              WITH DISTINCT doc
              RETURN {hash: doc.hash, tipo: coalesce(doc.tipo_codigo, doc.tipo_extraido),
                      ano: doc.ano_calendario} AS x ORDER BY x.hash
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
    periodo: str | None
    proprios: tuple[tuple[str, str, bool], ...]  # (hash, tipo, elegível pelo ano)

    @property
    def ganho(self) -> bool:
        return self.natureza == GANHO

    @property
    def darf_ganho(self) -> bool:
        return self.natureza == NATUREZA_DARF and self.codigo == CODIGO_GANHO

    def tem(self, tipos: Sequence[str]) -> bool:
        """Saiu de um documento ELEGÍVEL de algum dos tipos."""
        return any(t in tipos and ok for _, t, ok in self.proprios)

    def hashes(self, tipos: Sequence[str]) -> set[str]:
        return {h for h, t, ok in self.proprios if t in tipos and ok}


def _decimal(bruto: Any) -> Decimal | None:
    if bruto is None or str(bruto) in ("", "null"):
        return None
    try:
        return Decimal(str(bruto))
    except InvalidOperation:
        return None


def _texto(bruto: Any) -> str | None:
    return None if bruto is None or str(bruto) in ("", "null") else str(bruto)


def _elegivel(ano_doc: Any, ano: Any) -> bool:
    """Do ano-calendário do dossiê, ou sem ano (o de outro ano não vale)."""
    return ano_doc is None or (ano is not None and ano_doc == ano)


def _periodo_ok(a: _Fato, b: _Fato) -> bool:
    return a.periodo is None or b.periodo is None or a.periodo == b.periodo


def _compativeis(ganho: _Fato, darf: _Fato) -> bool:
    """Podem ser o mesmo imposto: o valor do DARF é o imposto do ganho e o período não difere."""
    if ganho.imposto is None or darf.valor is None or ganho.imposto <= 0:
        return False
    return abs(ganho.imposto - darf.valor) <= TOLERANCIA and _periodo_ok(ganho, darf)


def _par(f: _Fato, x: _Fato) -> tuple[_Fato, _Fato]:
    return (f, x) if f.ganho else (x, f)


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


def _status(tipos: Mapping[str, Sequence[str]], usados: set[str]) -> tuple[StatusGrafo1, ...]:
    """Do CONFRONTA e do TipoDocumento citados: aprovado só se os dois o são."""
    vistos: set[StatusGrafo1] = {
        "aprovado" if all(s == "aprovado" for s in tipos[t]) else "proposto" for t in usados
    }
    return tuple(sorted(vistos))


def _fato(f: Mapping[str, Any], ano: Any) -> _Fato:
    return _Fato(
        id=f["id"],
        natureza=f["natureza"],
        codigo=_texto(f["codigo"]),
        imposto=_decimal(f["imposto"]),
        valor=_decimal(f["valor"]),
        periodo=_texto(f.get("periodo")),
        proprios=tuple((x["hash"], x["tipo"], _elegivel(x["ano"], ano)) for x in f["proprios"]),
    )


@dataclass
class _Avaliacao:
    faltam: list[tuple[str, ...]]
    duvidas: list[tuple[str, ...]]
    candidatos: set[str]
    ambiguo: bool


def _avaliar_fato(
    f: _Fato, fatos: Sequence[_Fato], tipos: Mapping[str, Sequence[str]], r: Mapping[str, Any]
) -> _Avaliacao:
    por_id = {x.id: x for x in fatos}
    contrapartes = _contrapartes(f, fatos)
    do_mesmo_papel = [x for x in fatos if x.ganho == f.ganho and x.darf_ganho == f.darf_ganho]
    av = _Avaliacao([], [], set(), ambiguo=False)
    for grupo in _grupos(f):
        cobrados = tuple(t for t in grupo if t in tipos)  # sem CONFRONTA: não é cobrado
        if not cobrados or f.tem(cobrados):
            continue
        # a contraparte compatível que tem o documento: atende só se o par é o único possível
        cobertores = [x for x in contrapartes if _compativeis(*_par(f, x)) and x.tem(cobrados)]
        if len(cobertores) == 1:
            (x,) = cobertores
            rivais = [y for y in do_mesmo_papel if _compativeis(*_par(y, x))]
            if rivais == [f]:
                continue
        if cobertores:
            av.duvidas.append(cobrados)
            av.candidatos |= {h for x in cobertores for h in x.hashes(cobrados)}
            av.ambiguo = True
            continue
        vizinhas = [x for x in contrapartes if _periodo_ok(f, x)]
        soltos = {
            doc["hash"]
            for doc in r["documentos"]
            if doc["tipo"] in cobrados
            and (not doc["donos"] or any(por_id.get(o) in vizinhas for o in doc["donos"]))
        } - {h for h, _, _ in f.proprios}
        if soltos:
            av.duvidas.append(cobrados)
            av.candidatos |= soltos
        else:
            av.faltam.append(cobrados)
    return av


def _avaliar(r: Mapping[str, Any]) -> list[Achado]:
    tipos: dict[str, Sequence[str]] = {x["tipo"]: x["status"] for x in r["tipos"]}
    fatos = [_fato(f, r["ano"]) for f in r["fatos"]]
    # o DARF vem do TD-DARF: sem esse CONFRONTA, o DARF não é avaliado (o ganho, sim)
    alvos = [f for f in fatos if f.ganho or DARF in tipos]
    achados: list[Achado] = []
    for f in alvos:
        av = _avaliar_fato(f, fatos, tipos, r)
        if not av.faltam and not av.duvidas:
            continue
        partes = []
        if av.faltam:
            partes.append("falta " + "; ".join(" ou ".join(g) for g in av.faltam))
        if av.duvidas:
            partes.append(
                "há no dossiê documento de "
                + "; ".join(" ou ".join(g) for g in av.duvidas)
                + " que pode ser deste fato, mas não dá para ligá-lo a ele com certeza"
            )
        if any(not ok for _, _, ok in f.proprios):
            partes.append("o documento de outro ano-calendário ligado ao fato não vale para ele")
        rotulo = "do ganho de capital" if f.ganho else f"do DARF de código {f.codigo}"
        usados = {t for g in (*av.faltam, *av.duvidas) for t in g}
        citados = usados | ({DARF} if not f.ganho else set())  # o DARF cita o tipo de origem
        motivo = None if av.faltam else (MOTIVO_AMBIGUO if av.ambiguo else MOTIVO)
        achados.append(
            Achado(
                verificacao="V05",
                alvo=f"FatoFiscal:{f.id}",
                situacao="pendente" if av.faltam else "inconclusivo",
                motivo=motivo,
                explicacao=f"Apuração {rotulo}: " + "; ".join(partes) + ".",
                documentos=tuple(
                    f"Documento:{h}" for h in sorted({h for h, _, _ in f.proprios} | av.candidatos)
                ),
                refs=tuple(f"TipoDocumento:{t}" for t in sorted(citados)),
                status_grafo1=_status(tipos, citados),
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


__all__ = ["CONSULTA", "MOTIVO", "MOTIVO_AMBIGUO", "V05"]
