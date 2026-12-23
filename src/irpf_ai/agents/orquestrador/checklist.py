"""Checklist esperado x recebido de um dossiê (#169), DETERMINÍSTICO.

O Orquestrador monta, por dossiê, o que se espera receber e o que chegou:

- **Patrimônio:** cada item do dossiê (``ITEM_DO_DOSSIE``: o da declaração anterior e o do
  ano) com os grupos do ``EXIGE`` do seu ``TipoItem`` (grupo = documentos alternativos; grupos
  diferentes são todos exigidos). Rejeitado no Grafo 1 fica fora; proposto entra e é
  sinalizado. A agregação por item e grupo é a do Verificador (``regras.exigencias``).
  - Exigência condicional: a condição é avaliada em código pelos movimentos do ano, com as
    condições que o Verificador sabe avaliar (``regras.v04.CONDICOES``). Condição sem regra
    no código fica ``a_conferir`` quando o documento não veio.
- **e-CAC:** cada fonte pagadora do relatório (pede o informe de rendimentos) e cada DARF da
  relação (pede o comprovante). A situação sai das regras registradas do Verificador (a V01
  para as fontes e a V03 para os DARFs), sem repetir o casamento aqui: pendência vira
  ``faltando`` e inconclusivo, ``a_conferir``. Sem a regra registrada, ``a_conferir``.

Nada aqui decide apontamento (é o Verificador) nem tem CPF: só refs do grafo, códigos do
Grafo 1 e frases fixas.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, LiteralString

from pydantic import BaseModel, ConfigDict

import irpf_ai.checks.verificador.regras  # noqa: F401  (registra as regras em REGRAS)
from irpf_ai.checks.escopo import ITEM_DO_DOSSIE
from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.contrato import REGRAS, Achado, LeitorGrafo, StatusGrafo1
from irpf_ai.checks.verificador.motor import DossieInexistenteError
from irpf_ai.checks.verificador.regras import exigencias
from irpf_ai.checks.verificador.regras.v04 import CONDICOES

Situacao = Literal["recebido", "faltando", "outro_ano", "sem_ano", "nao_exigido", "a_conferir"]
Origem = Literal["patrimonio", "ecac"]

# Natureza da linha do e-CAC → (verificação que confere, tipo de documento esperado).
ECAC: Mapping[str, tuple[str, str]] = {
    "rendimento_tributavel_pj": ("V01", "TD-INFORME-RENDIMENTOS-PJ"),
    "imposto_pago_darf": ("V03", "TD-DARF"),
}

CONSULTA_ITENS: LiteralString = (
    """
MATCH (d:Dossie:Contribuinte {id: $dossie})
MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
WHERE """
    + ITEM_DO_DOSSIE
    + """
MATCH (ti:TipoItem:Normativo {codigo: i.tipo_codigo})-[e:EXIGE]->(td:TipoDocumento:Normativo)
WHERE coalesce(e.status, 'proposto') <> 'rejeitado'
  AND coalesce(ti.status, 'proposto') <> 'rejeitado'
  AND coalesce(td.status, 'proposto') <> 'rejeitado'
RETURN DISTINCT i.id AS item, d.ano_calendario AS ano,
  ti.codigo AS tipo_item, ti.nome AS tipo_item_nome, coalesce(ti.status, 'proposto') AS status_ti,
  e.grupo AS grupo, e.condicao AS condicao, coalesce(e.status, 'proposto') AS status_e,
  td.codigo AS tipo_documento, coalesce(td.status, 'proposto') AS status_td,
  COLLECT {
    MATCH (i)<-[:REFERE_SE_A]-(doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) = td.codigo
    RETURN {hash: doc.hash, ano: doc.ano_calendario} AS documento
  } AS documentos,
  COLLECT {
    MATCH (i)-[:TEM_MOVIMENTO]->(m:Movimento)
    WHERE m.data IS NOT NULL AND d.ano_calendario IS NOT NULL
      AND date(m.data).year = d.ano_calendario
    RETURN {id: m.id, tipo: m.tipo} AS movimento ORDER BY movimento.id
  } AS movimentos
ORDER BY item, grupo, tipo_documento
"""
)

CONSULTA_ECAC: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})-[:CONTEM]->(f:FatoFiscal {fonte_dado: 'ecac'})
WHERE f.natureza IN $naturezas
OPTIONAL MATCH (f)-[:EXTRAIDO_DE]->(doc:Documento)
RETURN f.id AS id, f.natureza AS natureza, doc.hash AS documento
ORDER BY id
"""


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ItemChecklist(_Modelo):
    """Uma linha do checklist: um grupo de documento esperado para um alvo."""

    origem: Origem
    alvo: str  # ItemPatrimonial:<id> ou FatoFiscal:<id> (a linha do e-CAC)
    tipo: str  # TipoItem do item, ou a natureza da linha do e-CAC
    grupo: str | None  # grupo do EXIGE (alternativos); None no e-CAC
    condicao: str | None  # texto da condição do EXIGE, quando há
    exigido: bool | None  # None: condição sem regra no código
    tipos_aceitos: tuple[str, ...]  # TipoDocumento que atendem o grupo
    situacao: Situacao
    documentos: tuple[str, ...]  # Documento:<hash> recebidos para o grupo (ou o do e-CAC)
    refs: tuple[str, ...]  # TipoItem, TipoDocumento e o Movimento que aciona a condição
    status_grafo1: tuple[StatusGrafo1, ...]  # proposto aparece sinalizado


class Checklist(_Modelo):
    dossie: str
    ano_calendario: int | None
    itens: tuple[ItemChecklist, ...]

    @property
    def faltando(self) -> tuple[ItemChecklist, ...]:
        return tuple(i for i in self.itens if i.situacao == "faltando")


def _status(status: set[str]) -> tuple[StatusGrafo1, ...]:
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in status)


def _gatilhos(grupo: exigencias.Grupo, item: exigencias.Item) -> list[str] | None:
    """Os movimentos que fazem a condição ocorrer; None se a condição não tem regra."""
    if grupo.condicao is None:
        return []
    tipos = CONDICOES.get(grupo.condicao)
    if tipos is None:
        return None
    return [mid for mid, tipo in item.movimentos if tipo in tipos]


def _situacao(grupo: exigencias.Grupo, exigido: bool | None) -> Situacao:
    if grupo.do_ano:
        return "recebido"
    if exigido is False:
        return "nao_exigido"
    if grupo.de_outro_ano:
        return "outro_ano"
    if grupo.sem_ano:
        return "sem_ano"
    return "a_conferir" if exigido is None else "faltando"


def _patrimonio(linhas: list[Any]) -> list[ItemChecklist]:
    saida: list[ItemChecklist] = []
    for item_id, item in sorted(exigencias.agrupar(linhas).items()):
        for nome, grupo in sorted(item.grupos.items()):
            gatilhos = _gatilhos(grupo, item)
            exigido = None if gatilhos is None else (grupo.condicao is None or bool(gatilhos))
            if item.ano is None and exigido is not False:
                situacao: Situacao = "recebido" if grupo.do_ano else "a_conferir"
            else:
                situacao = _situacao(grupo, exigido)
            documentos = sorted(
                f"Documento:{h}" for h in (*grupo.do_ano, *grupo.de_outro_ano, *grupo.sem_ano)
            )
            refs = (
                f"TipoItem:{item.tipo_item}",
                *(f"TipoDocumento:{t}" for t in sorted(set(grupo.tipos))),
                *(f"Movimento:{m}" for m in (gatilhos or [])),
            )
            saida.append(
                ItemChecklist(
                    origem="patrimonio",
                    alvo=f"ItemPatrimonial:{item_id}",
                    tipo=item.tipo_item,
                    grupo=nome,
                    condicao=grupo.condicao,
                    exigido=exigido,
                    tipos_aceitos=tuple(sorted(set(grupo.tipos))),
                    situacao=situacao,
                    documentos=tuple(documentos),
                    refs=refs,
                    status_grafo1=_status(item.status | grupo.status),
                )
            )
    return saida


async def _achados(leitor: LeitorGrafo, dossie: str, codigo: str) -> dict[str, Achado] | None:
    regra = REGRAS.get(codigo)
    if regra is None:
        return None
    return {a.alvo: a for a in await regra.avaliar(leitor, dossie)}


async def _ecac(leitor: LeitorGrafo, dossie: str) -> list[ItemChecklist]:
    linhas = await leitor.read(
        CONSULTA_ECAC, {"dossie": dossie, "naturezas": sorted(ECAC)}, timeout_s=10.0
    )
    por_regra: dict[str, dict[str, Achado] | None] = {}
    saida: list[ItemChecklist] = []
    for r in linhas:
        codigo, tipo_documento = ECAC[str(r["natureza"])]
        if codigo not in por_regra:
            por_regra[codigo] = await _achados(leitor, dossie, codigo)
        achados = por_regra[codigo]
        alvo = f"FatoFiscal:{r['id']}"
        achado = achados.get(alvo) if achados is not None else None
        if achados is None:
            situacao: Situacao = "a_conferir"  # a regra que confere ainda não existe
        elif achado is None:
            situacao = "recebido"
        else:
            situacao = "faltando" if achado.situacao == "pendente" else "a_conferir"
        documentos: tuple[str, ...] = (f"Documento:{r['documento']}",) if r["documento"] else ()
        if achado is not None:
            documentos = tuple(sorted({*documentos, *achado.documentos}))
        saida.append(
            ItemChecklist(
                origem="ecac",
                alvo=alvo,
                tipo=str(r["natureza"]),
                grupo=None,
                condicao=None,
                exigido=True,
                tipos_aceitos=(tipo_documento,),
                situacao=situacao,
                documentos=documentos,
                refs=(f"TipoDocumento:{tipo_documento}",),
                status_grafo1=achado.status_grafo1 if achado is not None else (),
            )
        )
    return saida


async def montar(leitor: LeitorGrafo, dossie: str) -> Checklist:
    """O checklist do dossiê: patrimônio (EXIGE) e e-CAC, em ordem estável. Levanta
    ``DossieInexistenteError`` se o dossiê não está no Grafo 2."""
    dossies = await leitor.read(consultas.DOSSIE, {"dossie": dossie}, timeout_s=10.0)
    if not dossies:
        raise DossieInexistenteError(dossie)
    bruto = dossies[0]["ano_calendario"]
    ano = bruto if isinstance(bruto, int) and not isinstance(bruto, bool) else None
    linhas = list(await leitor.read(CONSULTA_ITENS, {"dossie": dossie}, timeout_s=10.0))
    itens = [*_patrimonio(linhas), *await _ecac(leitor, dossie)]
    return Checklist(dossie=dossie, ano_calendario=ano, itens=tuple(itens))


__all__ = ["CONSULTA_ECAC", "CONSULTA_ITENS", "ECAC", "Checklist", "ItemChecklist", "montar"]
