"""Fontes pagadoras: o relatório do e-CAC (esperado) contra os informes recebidos (#132, ADR 0010).

Base comum da V01 (completude) e da V08 (consistência). Uma consulta por dossiê traz:

- **esperado:** os `FatoFiscal` com `fonte_dado = 'ecac'` extraídos do relatório de fontes
  pagadoras que INTEGRA o dossiê: `rendimento_tributavel_pj` (rendimento e IRRF) e
  `rendimento_exclusivo_pj` com `codigo = '13o'` (13º e IRRF do 13º);
- **recebido:** os mesmos fatos, com `coalesce(fonte_dado, 'declaracao') <> 'ecac'`, extraídos de
  um informe de rendimentos PJ do dossiê (o sintético do #11 não tem `fonte_dado`; a ingestão,
  `'documento'`);
- os informes PJ do dossiê **sem fato** (extração em revisão ou nada extraído), com o emissor
  quando se sabe, e os relatórios em revisão.

O tipo do documento é `coalesce(tipo_codigo, tipo_extraido)`: o do Classificador ou do
consultor; sem ele, o do Extrator. O CNPJ do fato é `contraparte_cnpj` (Extrator) ou o da
`CONTRAPARTE` (sintético do #11).

**Fonte** = CNPJ + ano + pessoa: as linhas e os fatos da mesma fonte são somados antes de
comparar. A pessoa é quem está no relatório (`EM_NOME_DE`) e o beneficiário do recebido; quando
um dos lados não a tem, ela não separa. O alvo do achado é a linha do rendimento tributável da
fonte no relatório (a do 13º só quando é a única). Valores em `Decimal`, comparados em código.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, LiteralString

RELATORIO = "TD-RELATORIO-FONTES-PAGADORAS"
INFORME = "TD-INFORME-RENDIMENTOS-PJ"
TRIBUTAVEL = "rendimento_tributavel_pj"
EXCLUSIVO = "rendimento_exclusivo_pj"
DECIMO_TERCEIRO = "13o"
TIPOS = (RELATORIO, INFORME)
CENTAVO = Decimal("0.01")

CONSULTA: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN d.ano_calendario AS ano,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal {fonte_dado: 'ecac'})-[:EXTRAIDO_DE]->(doc:Documento)
          -[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) = $relatorio
      AND (f.natureza = $tributavel OR (f.natureza = $exclusivo AND f.codigo = $decimo))
    RETURN {id: f.id, natureza: f.natureza, valor: f.valor, imposto: f.imposto,
            ano: f.ano_calendario, documento: doc.hash,
            cnpj: coalesce(f.contraparte_cnpj,
                           head(COLLECT { MATCH (f)-[:CONTRAPARTE]->(pj:PessoaJuridica)
                                          RETURN pj.cnpj ORDER BY pj.cnpj })),
            pessoas: COLLECT { MATCH (doc)-[:EM_NOME_DE]->(p:PessoaFisica)
                               RETURN elementId(p) AS p ORDER BY p }} AS fato
    ORDER BY fato.id
  } AS esperados,
  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal)-[:EXTRAIDO_DE]->(doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(f.fonte_dado, 'declaracao') <> 'ecac'
      AND coalesce(doc.tipo_codigo, doc.tipo_extraido) = $informe
      AND (f.natureza = $tributavel OR (f.natureza = $exclusivo AND f.codigo = $decimo))
    RETURN {id: f.id, natureza: f.natureza, valor: f.valor, imposto: f.imposto,
            ano: coalesce(f.ano_calendario, doc.ano_calendario), documento: doc.hash,
            cnpj: coalesce(f.contraparte_cnpj,
                           head(COLLECT { MATCH (f)-[:CONTRAPARTE]->(pj:PessoaJuridica)
                                          RETURN pj.cnpj ORDER BY pj.cnpj })),
            pessoas: CASE WHEN EXISTS { (f)-[:BENEFICIARIO]->(:PessoaFisica) }
              THEN COLLECT { MATCH (f)-[:BENEFICIARIO]->(p:PessoaFisica)
                             RETURN elementId(p) AS p ORDER BY p }
              ELSE COLLECT { MATCH (doc)-[:EM_NOME_DE]->(p:PessoaFisica)
                             RETURN elementId(p) AS p ORDER BY p } END} AS fato
    ORDER BY fato.id
  } AS recebidos,
  COLLECT {
    MATCH (doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) = $informe
      AND (coalesce(doc.extracao_status, 'ok') <> 'ok'
           OR NOT EXISTS { MATCH (x:FatoFiscal)-[:EXTRAIDO_DE]->(doc)
                           WHERE coalesce(x.fonte_dado, 'declaracao') <> 'ecac' })
    RETURN {hash: doc.hash,
            emissores: COLLECT { MATCH (doc)-[:EMITIDO_POR]->(pj:PessoaJuridica)
                                 RETURN pj.cnpj ORDER BY pj.cnpj }} AS informe
    ORDER BY informe.hash
  } AS informes_sem_fato,
  COUNT {
    MATCH (doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) = $relatorio
      AND coalesce(doc.extracao_status, 'ok') <> 'ok'
  } AS relatorios_em_revisao
"""

PARAMETROS = {
    "relatorio": RELATORIO,
    "informe": INFORME,
    "tributavel": TRIBUTAVEL,
    "exclusivo": EXCLUSIVO,
    "decimo": DECIMO_TERCEIRO,
}


def dinheiro(valor: object) -> Decimal:
    """Valor do grafo (float ou texto) em `Decimal` de centavos; ausente vale zero."""
    if valor is None or isinstance(valor, bool):
        return Decimal("0.00")
    return Decimal(str(valor)).quantize(CENTAVO)


@dataclass(frozen=True)
class Fato:
    id: str
    natureza: str
    valor: Decimal
    imposto: Decimal
    ano: int | None
    documento: str
    cnpj: str | None
    pessoas: frozenset[str]

    @property
    def ref(self) -> str:
        return f"FatoFiscal:{self.id}"

    def campo(self, nome: str) -> Decimal:
        return self.valor if nome == "valor" else self.imposto


def _fato(r: Mapping[str, Any]) -> Fato:
    ano = r.get("ano")
    return Fato(
        id=str(r["id"]),
        natureza=str(r["natureza"]),
        valor=dinheiro(r.get("valor")),
        imposto=dinheiro(r.get("imposto")),
        ano=ano if isinstance(ano, int) and not isinstance(ano, bool) else None,
        documento=str(r["documento"]),
        cnpj=str(r["cnpj"]) if r.get("cnpj") else None,
        pessoas=frozenset(str(p) for p in r.get("pessoas") or ()),
    )


@dataclass
class Fonte:
    """Uma fonte pagadora (CNPJ + ano + pessoa) com os fatos de um lado."""

    cnpj: str
    ano: int | None
    pessoas: frozenset[str]
    fatos: list[Fato] = field(default_factory=list)

    @property
    def alvo(self) -> Fato:
        tributaveis = [f for f in self.fatos if f.natureza == TRIBUTAVEL]
        return min(tributaveis or self.fatos, key=lambda f: f.id)

    @property
    def documentos(self) -> tuple[str, ...]:
        return tuple(sorted({f"Documento:{f.documento}" for f in self.fatos}))

    def soma(self, natureza: str, campo: str) -> Decimal:
        return sum((f.campo(campo) for f in self.fatos if f.natureza == natureza), Decimal("0.00"))

    def primeiro(self, natureza: str) -> Fato | None:
        candidatos = [f for f in self.fatos if f.natureza == natureza]
        return min(candidatos, key=lambda f: f.id) if candidatos else None

    def tem(self, natureza: str) -> bool:
        return any(f.natureza == natureza for f in self.fatos)


def _agrupar(fatos: Iterable[Fato]) -> list[Fonte]:
    fontes: dict[tuple[str, int | None, frozenset[str]], Fonte] = {}
    for f in fatos:
        if f.cnpj is None:
            continue  # sem CNPJ não há chave: a extração já manda isso para revisão
        chave = (f.cnpj, f.ano, f.pessoas)
        fontes.setdefault(chave, Fonte(f.cnpj, f.ano, f.pessoas)).fatos.append(f)
    return sorted(fontes.values(), key=lambda x: x.alvo.id)


def _mesma_pessoa(a: frozenset[str], b: frozenset[str]) -> bool:
    return not a or not b or bool(a & b)


@dataclass(frozen=True)
class InformeSemFato:
    hash: str
    emissores: frozenset[str]

    def pode_ser_de(self, cnpj: str) -> bool:
        """Sem emissor conhecido, o informe ilegível pode ser de qualquer fonte."""
        return not self.emissores or cnpj in self.emissores


@dataclass
class Dados:
    """O relatório e os informes de um dossiê, já agrupados por fonte."""

    ano: int | None
    esperadas: list[Fonte]
    recebidas: list[Fonte]
    informes_sem_fato: list[InformeSemFato]
    relatorios_em_revisao: int

    def do_ano(self, fonte: Fonte) -> bool:
        return self.ano is not None and fonte.ano in (None, self.ano)

    def recebidas_de(self, esperada: Fonte) -> list[Fonte]:
        """As fontes recebidas que casam com a esperada: mesmo CNPJ, ano compatível e
        mesma pessoa (quando os dois lados a têm)."""
        ano = esperada.ano if esperada.ano is not None else self.ano
        return [
            r for r in self.recebidas
            if r.cnpj == esperada.cnpj and r.ano in (None, ano)
            and _mesma_pessoa(esperada.pessoas, r.pessoas)
        ]  # fmt: skip

    def ilegiveis_de(self, cnpj: str) -> list[InformeSemFato]:
        return [i for i in self.informes_sem_fato if i.pode_ser_de(cnpj)]

    @property
    def pessoas_do_relatorio(self) -> frozenset[str]:
        return frozenset().union(*(f.pessoas for f in self.esperadas))


def ler(registros: Sequence[Any]) -> Dados | None:
    """Os dados do dossiê, ou None se ele não existe."""
    if not registros:
        return None
    r = registros[0]
    ano = r["ano"] if isinstance(r["ano"], int) and not isinstance(r["ano"], bool) else None
    return Dados(
        ano=ano,
        esperadas=_agrupar(_fato(f) for f in r["esperados"]),
        recebidas=_agrupar(_fato(f) for f in r["recebidos"]),
        informes_sem_fato=[
            InformeSemFato(str(i["hash"]), frozenset(str(e) for e in i["emissores"] or ()))
            for i in r["informes_sem_fato"]
        ],
        relatorios_em_revisao=int(r["relatorios_em_revisao"] or 0),
    )


def reais(valor: Decimal) -> str:
    """R$ no formato brasileiro, montado em código (nunca pelo modelo)."""
    inteiro, _, centavos = f"{valor:,.2f}".partition(".")
    return f"R$ {inteiro.replace(',', '.')},{centavos}"


__all__ = [
    "CENTAVO",
    "CONSULTA",
    "INFORME",
    "PARAMETROS",
    "RELATORIO",
    "TIPOS",
    "TRIBUTAVEL",
    "Dados",
    "Fato",
    "Fonte",
    "InformeSemFato",
    "dinheiro",
    "ler",
    "reais",
]
