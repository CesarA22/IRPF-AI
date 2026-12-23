"""Fontes pagadoras: o relatório do e-CAC (esperado) contra os informes recebidos (#132, ADR 0010).

Base comum da V01 (completude) e da V08 (consistência). Uma consulta por dossiê traz:

- **esperado:** os `FatoFiscal` com `fonte_dado = 'ecac'` extraídos do relatório de fontes
  pagadoras que INTEGRA o dossiê: `rendimento_tributavel_pj` (rendimento e IRRF) e
  `rendimento_exclusivo_pj` com `codigo = '13o'` (13º e IRRF do 13º);
- **informes:** cada informe de rendimentos PJ do dossiê, como DOCUMENTO: se a extração está ok,
  se é de outro período (`divergencia_periodo`: o Extrator não gera fato), o ano, a pessoa, os
  CNPJs que ele comprova (dos fatos e do `EMITIDO_POR`) e os fatos recebidos, de qualquer
  natureza (`coalesce(fonte_dado, 'declaracao') <> 'ecac'`);
- os relatórios em revisão.

O tipo do documento é `coalesce(tipo_codigo, tipo_extraido)`: o do Classificador ou do
consultor; sem ele, o do Extrator. O CNPJ do fato é `contraparte_cnpj` (Extrator) ou o da
`CONTRAPARTE` (sintético do #11).

**Pessoa** é o membro do dossiê ligado ao fato por `BENEFICIARIO` (o Extrator liga o
beneficiário conferido, #172; o sintético do #11 também); sem ele, quem está no documento
(`EM_NOME_DE`). Quando um dos lados não tem pessoa, ela não separa (o dado desconhecido).

**Fonte esperada** = CNPJ + ano + pessoa; sem pessoa, o próprio relatório separa, para dois
relatórios sem dono conhecido não se somarem. As linhas da mesma fonte são somadas. O alvo do
achado é a linha do rendimento tributável da fonte (a do 13º só quando é a única).

**Presença** (V01) e **valores** (V08) são separados. Um informe legível da fonte (o CNPJ dela,
período compatível, a mesma pessoa) a COBRE mesmo sem rendimento comparável (ex.: só lucros); os
valores comparáveis são só os do rendimento tributável e do 13º. Um informe sem a fonte
confirmada (ilegível, ou legível sem CNPJ nenhum) que PODE ser dela a deixa em dúvida. O que
comprovadamente não é dela (outro CNPJ, outro período ou outra pessoa conhecida) não conta.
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
    RETURN {id: f.id, natureza: f.natureza, codigo: f.codigo, valor: f.valor,
            imposto: f.imposto, ano: f.ano_calendario, documento: doc.hash,
            cnpj: coalesce(f.contraparte_cnpj,
                           head(COLLECT { MATCH (f)-[:CONTRAPARTE]->(pj:PessoaJuridica)
                                          RETURN pj.cnpj AS c ORDER BY c })),
            pessoas: CASE WHEN EXISTS { (f)-[:BENEFICIARIO]->(:PessoaFisica) }
              THEN COLLECT { MATCH (f)-[:BENEFICIARIO]->(p:PessoaFisica)
                             RETURN elementId(p) AS p ORDER BY p }
              ELSE COLLECT { MATCH (doc)-[:EM_NOME_DE]->(p:PessoaFisica)
                             RETURN elementId(p) AS p ORDER BY p } END} AS fato
    ORDER BY fato.id
  } AS esperados,
  COLLECT {
    MATCH (doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) = $informe
    RETURN {hash: doc.hash, ok: coalesce(doc.extracao_status, 'ok') = 'ok',
            divergente: coalesce(doc.divergencia_periodo, false), ano: doc.ano_calendario,
            pessoas: COLLECT { MATCH (doc)-[:EM_NOME_DE]->(p:PessoaFisica)
                               RETURN elementId(p) AS p ORDER BY p },
            emissores: COLLECT { MATCH (doc)-[:EMITIDO_POR]->(pj:PessoaJuridica)
                                 RETURN pj.cnpj AS c ORDER BY c },
            fatos: COLLECT {
              MATCH (d)-[:CONTEM]->(f:FatoFiscal)-[:EXTRAIDO_DE]->(doc)
              WHERE coalesce(f.fonte_dado, 'declaracao') <> 'ecac'
              RETURN {id: f.id, natureza: f.natureza, codigo: f.codigo, valor: f.valor,
                      imposto: f.imposto, ano: f.ano_calendario, documento: doc.hash,
                      cnpj: coalesce(f.contraparte_cnpj,
                                     head(COLLECT { MATCH (f)-[:CONTRAPARTE]->(pj:PessoaJuridica)
                                                    RETURN pj.cnpj AS c ORDER BY c })),
                      pessoas: COLLECT { MATCH (f)-[:BENEFICIARIO]->(p:PessoaFisica)
                                         RETURN elementId(p) AS p ORDER BY p }} AS fato
              ORDER BY fato.id
            }} AS informe
    ORDER BY informe.hash
  } AS informes,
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


def _inteiro(valor: object) -> int | None:
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else None


def mesma_pessoa(a: frozenset[str], b: frozenset[str]) -> bool:
    """Pessoa desconhecida de um dos lados não separa; as duas conhecidas precisam bater."""
    return not a or not b or bool(a & b)


@dataclass(frozen=True)
class Fato:
    id: str
    natureza: str
    codigo: str | None
    valor: Decimal
    imposto: Decimal
    ano: int | None
    documento: str
    cnpj: str | None
    pessoas: frozenset[str]

    @property
    def ref(self) -> str:
        return f"FatoFiscal:{self.id}"

    @property
    def comparavel(self) -> bool:
        """Rendimento tributável ou 13º: o que o relatório do e-CAC também traz."""
        return self.natureza == TRIBUTAVEL or (
            self.natureza == EXCLUSIVO and self.codigo == DECIMO_TERCEIRO
        )

    def campo(self, nome: str) -> Decimal:
        return self.valor if nome == "valor" else self.imposto


def _fato(r: Mapping[str, Any]) -> Fato:
    return Fato(
        id=str(r["id"]),
        natureza=str(r["natureza"]),
        codigo=str(r["codigo"]) if r.get("codigo") is not None else None,
        valor=dinheiro(r.get("valor")),
        imposto=dinheiro(r.get("imposto")),
        ano=_inteiro(r.get("ano")),
        documento=str(r["documento"]),
        cnpj=str(r["cnpj"]) if r.get("cnpj") else None,
        pessoas=frozenset(str(p) for p in r.get("pessoas") or ()),
    )


def soma(fatos: Iterable[Fato], natureza: str, campo: str) -> Decimal:
    return sum((f.campo(campo) for f in fatos if f.natureza == natureza), Decimal("0.00"))


@dataclass
class Fonte:
    """Uma fonte pagadora esperada (CNPJ + ano + pessoa), com as linhas do relatório."""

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


def _agrupar(fatos: Iterable[Fato]) -> list[Fonte]:
    fontes: dict[tuple[str, int | None, frozenset[str] | str], Fonte] = {}
    for f in fatos:
        if f.cnpj is None:
            continue  # sem CNPJ não há chave: a extração já manda isso para revisão
        quem: frozenset[str] | str = f.pessoas or f.documento
        fontes.setdefault((f.cnpj, f.ano, quem), Fonte(f.cnpj, f.ano, f.pessoas)).fatos.append(f)
    return sorted(fontes.values(), key=lambda x: x.alvo.id)


@dataclass(frozen=True)
class Informe:
    """Um informe de rendimentos PJ do dossiê, como documento."""

    hash: str
    ok: bool  # extração ok (não em revisão)
    divergente: bool  # de outro período (o Extrator não gera fato dele)
    ano: int | None
    pessoas: frozenset[str]  # beneficiário dos fatos; sem ele, quem está no documento
    cnpjs: frozenset[str]  # dos fatos e do emissor: a fonte que o informe comprova
    fatos: tuple[Fato, ...]

    @property
    def ref(self) -> str:
        return f"Documento:{self.hash}"

    @property
    def legivel(self) -> bool:
        return self.ok and not self.divergente and bool(self.fatos)

    def no_periodo(self, ano: int | None) -> bool:
        return not self.divergente and (self.ano is None or ano is None or self.ano == ano)


def _informe(r: Mapping[str, Any]) -> Informe:
    fatos = tuple(_fato(f) for f in r["fatos"])
    beneficiarios = frozenset().union(*(f.pessoas for f in fatos))
    cnpjs = {f.cnpj for f in fatos if f.cnpj} | {str(e) for e in r.get("emissores") or ()}
    return Informe(
        hash=str(r["hash"]),
        ok=bool(r["ok"]),
        divergente=bool(r["divergente"]),
        ano=_inteiro(r.get("ano")),
        pessoas=beneficiarios or frozenset(str(p) for p in r.get("pessoas") or ()),
        cnpjs=frozenset(cnpjs),
        fatos=fatos,
    )


@dataclass
class Dados:
    """O relatório e os informes de um dossiê."""

    ano: int | None
    esperadas: list[Fonte]
    informes: list[Informe]
    relatorios_em_revisao: int

    def ano_de(self, fonte: Fonte) -> int | None:
        return fonte.ano if fonte.ano is not None else self.ano

    def do_ano(self, fonte: Fonte) -> bool:
        return self.ano is not None and fonte.ano in (None, self.ano)

    def cobrem(self, esperada: Fonte) -> list[Informe]:
        """Os informes legíveis que comprovam a fonte: o CNPJ dela, período compatível e a
        mesma pessoa. Basta um, mesmo sem rendimento comparável (presença, V01)."""
        ano = self.ano_de(esperada)
        return [
            i for i in self.informes
            if i.legivel and i.no_periodo(ano) and esperada.cnpj in i.cnpjs
            and mesma_pessoa(esperada.pessoas, i.pessoas)
        ]  # fmt: skip

    def em_duvida(self, esperada: Fonte) -> list[Informe]:
        """Os informes sem a fonte confirmada que PODEM ser desta: ilegíveis, ou legíveis sem
        CNPJ nenhum, com o emissor (se conhecido) igual, no período e da mesma pessoa (se
        conhecida). Outro período ou outra pessoa conhecida descartam o informe."""
        ano = self.ano_de(esperada)
        return [
            i for i in self.informes
            if (not i.legivel or not i.cnpjs) and i.no_periodo(ano)
            and (not i.cnpjs or esperada.cnpj in i.cnpjs)
            and mesma_pessoa(esperada.pessoas, i.pessoas)
        ]  # fmt: skip

    def recebidos(self, esperada: Fonte, informes: Iterable[Informe]) -> list[Fato]:
        """Os fatos comparáveis dos informes que cobrem a fonte (valores, V08)."""
        return [
            f for i in informes for f in i.fatos
            if f.comparavel and f.cnpj in (None, esperada.cnpj)
            and mesma_pessoa(esperada.pessoas, f.pessoas or i.pessoas)
        ]  # fmt: skip

    @property
    def pessoas_do_relatorio(self) -> frozenset[str]:
        return frozenset().union(*(f.pessoas for f in self.esperadas))


def ler(registros: Sequence[Any]) -> Dados | None:
    """Os dados do dossiê, ou None se ele não existe."""
    if not registros:
        return None
    r = registros[0]
    return Dados(
        ano=_inteiro(r["ano"]),
        esperadas=_agrupar(_fato(f) for f in r["esperados"]),
        informes=[_informe(i) for i in r["informes"]],
        relatorios_em_revisao=int(r["relatorios_em_revisao"] or 0),
    )


def reais(valor: Decimal) -> str:
    """R$ no formato brasileiro, montado em código (nunca pelo modelo)."""
    inteiro, _, centavos = f"{valor:,.2f}".partition(".")
    return f"R$ {inteiro.replace(',', '.')},{centavos}"


__all__ = [
    "CENTAVO",
    "CONSULTA",
    "EXCLUSIVO",
    "INFORME",
    "PARAMETROS",
    "RELATORIO",
    "TIPOS",
    "TRIBUTAVEL",
    "Dados",
    "Fato",
    "Fonte",
    "Informe",
    "dinheiro",
    "ler",
    "mesma_pessoa",
    "reais",
    "soma",
]
