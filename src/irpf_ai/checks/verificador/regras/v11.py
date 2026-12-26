"""V11: titularidade e período (#132).

"O CPF do documento é do contribuinte ou de dependente, e o ano-calendário do documento
corresponde ao exercício." A V11 vale para todos os documentos que INTEGRAM o dossiê.

- **Tipo do documento:** o do Classificador ou do consultor (``tipo_codigo``); sem ele, o da
  carga especializada (``tipo_extraido``, ADR 0006: a declaração anterior que chega pela
  ingestão antes da classificação).
- **Titularidade:** o documento está ``EM_NOME_DE`` uma pessoa que não é titular nem
  dependente do dossiê, ou que não é a dona conhecida do alvo (quem ``POSSUI`` o item, ou o
  ``BENEFICIARIO`` do fato): o informe da poupança do titular em nome da cônjuge diverge,
  mesmo que ela seja dependente. Dono desconhecido não conta como divergência. A declaração
  anterior, que está em nome do titular e declara os bens dos dependentes, só precisa ser de
  pessoa do dossiê. Na ingestão, também quando o Extrator mandou o documento
  para revisão por "pessoa fora do dossiê" (a comparação dos pseudônimos já foi feita em
  código, ADR 0009).
- **Período:** o ``ano_calendario`` do documento difere do esperado, ou o Extrator marcou
  ``divergencia_periodo`` (ADR 0009). O esperado é o ano do dossiê; para a declaração
  anterior, o ano anterior (ADR 0003). Documento atemporal (escritura, matrícula, contrato,
  ato, ata de lucros) fica fora da checagem de período: a ata de 2025 vale para o lucro pago em
  2026 (#222).
- **Alvo:** o item a que o documento se refere, quando é um só; senão o fato extraído dele,
  quando é um só; senão o próprio documento. Um achado por alvo, ``divergente``, com o ano
  comparado em ``valores`` (em código, ``Decimal``). Nenhum nome nem pseudônimo vai na
  explicação.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, ClassVar, LiteralString

from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, ValorComparado, registrar
from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR

# Documentos sem ano-calendário próprio: valem de um ano para outro (o período não se aplica).
# TODO(#132): mover para um atributo do TipoDocumento no Grafo 1 (seed, com o Garimpo).
ATEMPORAIS = frozenset(
    {
        "TD-ESCRITURA",
        "TD-MATRICULA",
        "TD-CONTRATO-MUTUO",
        "TD-CONTRATO-FINANCIAMENTO",
        "TD-ATO-SOCIETARIO",
        "TD-ATA-APROVACAO-LUCROS",
        "TD-INSTRUMENTO-DOACAO",
        "TD-DOCUMENTO-DEPENDENTE",
        "TD-CONFIRMACAO-CADASTRAL",
    }
)
PESSOA_FORA = "pessoa fora do dossiê"  # motivo fixo do Extrator (pipelines.extrator_processar)

CONSULTA: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
MATCH (doc:Documento)-[:INTEGRA]->(d)
OPTIONAL MATCH (doc)-[:EM_NOME_DE]->(p:PessoaFisica)
WITH d, doc, collect(DISTINCT p) AS pessoas
RETURN doc.hash AS hash, coalesce(doc.tipo_codigo, doc.tipo_extraido) AS tipo,
  doc.ano_calendario AS ano_documento,
  d.ano_calendario AS ano, coalesce(doc.divergencia_periodo, false) AS divergencia_periodo,
  coalesce(doc.extracao_motivos, []) AS motivos,
  size(pessoas) AS com_pessoa,
  size([x IN pessoas WHERE NOT EXISTS { (x)-[:TITULAR_DE|DEPENDENTE_EM]->(d) }]) AS de_fora,
  COLLECT {
    MATCH (doc)-[:REFERE_SE_A]->(i:ItemPatrimonial)
    RETURN {id: i.id, tem_dono: EXISTS { (:PessoaFisica)-[:POSSUI]->(i) },
            do_dono: size([x IN pessoas WHERE EXISTS { (x)-[:POSSUI]->(i) }]) > 0}
      AS item ORDER BY item.id
  } AS itens,
  COLLECT {
    MATCH (f:FatoFiscal)-[:EXTRAIDO_DE]->(doc)
    RETURN {id: f.id, tem_dono: EXISTS { (f)-[:BENEFICIARIO]->(:PessoaFisica) },
            do_dono: size([x IN pessoas WHERE EXISTS { (f)-[:BENEFICIARIO]->(x) }]) > 0}
      AS fato ORDER BY fato.id
  } AS fatos
ORDER BY hash
"""


@dataclass
class _Alvo:
    documentos: list[str] = field(default_factory=list)
    titularidade: bool = False
    periodo: bool = False
    valores: list[ValorComparado] = field(default_factory=list)


def _alvo(r: Any) -> str:
    if len(r["itens"]) == 1:
        return f"ItemPatrimonial:{r['itens'][0]['id']}"
    if not r["itens"] and len(r["fatos"]) == 1:
        return f"FatoFiscal:{r['fatos'][0]['id']}"
    return f"Documento:{r['hash']}"


def _fora_do_dono(r: Any) -> bool:
    """Em nome de alguém, mas não do dono CONHECIDO do item (ou do beneficiário do fato) a que
    se refere. Dono desconhecido não é evidência de divergência. A declaração anterior está em
    nome do titular e declara os bens dos dependentes (ADR 0006): nela a titularidade é só o
    pertencimento ao dossiê."""
    if not r["com_pessoa"] or r["tipo"] == DECLARACAO_ANTERIOR:
        return False
    alvos = r["itens"] or r["fatos"]
    return any(a["tem_dono"] and not a["do_dono"] for a in alvos)


def _esperado(tipo: str | None, ano: int) -> int:
    return ano - 1 if tipo == DECLARACAO_ANTERIOR else ano


def _avaliar(linhas: list[Any], dossie: str) -> list[Achado]:
    alvos: dict[str, _Alvo] = {}
    for r in linhas:
        tipo, ano, ano_doc = r["tipo"], r["ano"], r["ano_documento"]
        titularidade = r["de_fora"] > 0 or PESSOA_FORA in r["motivos"] or _fora_do_dono(r)
        periodo_comparavel = tipo not in ATEMPORAIS and isinstance(ano, int)
        ano_diverge = (
            periodo_comparavel and isinstance(ano_doc, int) and ano_doc != _esperado(tipo, ano)
        )
        periodo = ano_diverge or (tipo not in ATEMPORAIS and bool(r["divergencia_periodo"]))
        if not (titularidade or periodo):
            continue
        alvo = alvos.setdefault(_alvo(r), _Alvo())
        documento = f"Documento:{r['hash']}"
        alvo.documentos.append(documento)
        alvo.titularidade |= titularidade
        alvo.periodo |= periodo
        if ano_diverge:
            alvo.valores.append(
                ValorComparado(
                    campo="ano_calendario",
                    unidade="ano",
                    declarado=Decimal(_esperado(tipo, ano)),
                    no_documento=Decimal(ano_doc),
                    ref_declarado=f"Dossie:{dossie}",
                    ref_documento=documento,
                )
            )
    achados = []
    for nome, a in sorted(alvos.items()):
        partes = []
        if a.titularidade:
            partes.append(
                "documento em nome de pessoa que não é a dona do item ou do fato, ou que não é"
                " titular nem dependente do dossiê"
            )
        if a.periodo:
            partes.append("ano-calendário do documento diferente do esperado para o dossiê")
        achados.append(
            Achado(
                verificacao="V11",
                alvo=nome,
                situacao="divergente",
                explicacao="; ".join(partes).capitalize() + ".",
                documentos=tuple(sorted(set(a.documentos))),
                refs=(f"Dossie:{dossie}",),
                valores=tuple(a.valores),
            )
        )
    return achados


@registrar
class V11:
    codigo: ClassVar[str] = "V11"
    versao: ClassVar[str] = "v11-0.3"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(CONSULTA, {"dossie": dossie}, timeout_s=10.0)
        return _avaliar(list(linhas), dossie)


__all__ = ["ATEMPORAIS", "CONSULTA", "PESSOA_FORA", "V11"]
