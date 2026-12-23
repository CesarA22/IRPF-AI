"""Checklist esperado x recebido de um dossiê (#169), DETERMINÍSTICO.

O Orquestrador monta, por dossiê, o que se espera receber e o que chegou:

- **Patrimônio:** cada item do dossiê (``ITEM_DO_DOSSIE``: o da declaração anterior e o do
  ano) com os grupos do ``EXIGE`` do seu ``TipoItem`` (grupo = documentos alternativos; grupos
  diferentes são todos exigidos). Rejeitado no Grafo 1 fica fora; proposto entra e é
  sinalizado. A agregação por item e grupo é a do Verificador (``regras.exigencias``).
  - Exigência condicional: a condição é avaliada em código pelos movimentos do ano, com as
    condições que o Verificador sabe avaliar (``regras.v04.CONDICOES``). Condição sem regra
    no código fica ``a_conferir`` quando o documento não veio; dossiê sem ano-calendário
    também (sem o ano não se sabe se a condição anual ocorreu).
- **e-CAC:** cada fonte pagadora do relatório (pede o informe de rendimentos: uma linha,
  com o rendimento tributável, o 13º ou os dois) e cada DARF da relação (pede o
  comprovante). ``recebido`` só com cobertura comprovada, citando o comprovante:
  - DARF: o casamento da V03 linha a linha (``v03.conferir``), sem refazê-lo aqui. Coberta
    vira ``recebido``; pendente, ``faltando``; ambígua, sem valor, fora dos códigos da V03 ou
    V03 sem avaliação (rejeitada, ausente ou sem âncora), ``a_conferir`` com o motivo.
  - Fonte: a V01 registrada. Pendência vira ``faltando``; o resto fica ``a_conferir``
    enquanto a V01 não informar a cobertura por linha (como a V03 faz).
  - ``status_grafo1``: o da Verificação e o dos tipos e vínculos da regra, inclusive na
    linha sem achado (proposto aparece sinalizado, como no motor).

Nada aqui decide apontamento (é o Verificador) nem tem CPF: só refs do grafo, códigos do
Grafo 1 e frases fixas.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any, Literal, LiteralString

from pydantic import BaseModel, ConfigDict

import irpf_ai.checks.verificador.regras  # noqa: F401  (registra as regras em REGRAS)
from irpf_ai.agents.extrator.grafo import SUFIXO_13O
from irpf_ai.checks.escopo import ITEM_DO_DOSSIE
from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.contrato import REGRAS, Achado, LeitorGrafo, StatusGrafo1
from irpf_ai.checks.verificador.motor import (
    PROPOSTO,
    DossieInexistenteError,
    refs_normativas,
    status_normativo,
)
from irpf_ai.checks.verificador.regras import exigencias, v03
from irpf_ai.checks.verificador.regras.v04 import CONDICOES

Situacao = Literal["recebido", "faltando", "outro_ano", "sem_ano", "nao_exigido", "a_conferir"]
Origem = Literal["patrimonio", "ecac"]

# Natureza da linha do e-CAC → (verificação que confere, tipo de documento esperado). O 13º
# sozinho também pede o informe da fonte (a linha do relatório pode não ter tributável).
ECAC: Mapping[str, tuple[str, str]] = {
    "rendimento_tributavel_pj": ("V01", "TD-INFORME-RENDIMENTOS-PJ"),
    "rendimento_exclusivo_pj": ("V01", "TD-INFORME-RENDIMENTOS-PJ"),
    "imposto_pago_darf": ("V03", "TD-DARF"),
}
_PRINCIPAL = ("rendimento_tributavel_pj", "imposto_pago_darf")  # o alvo da linha, se houver

Resolvedor = Callable[[LeitorGrafo, list[str], float], Awaitable[Mapping[str, str]]]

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
    motivo: str | None = None  # por que ficou a_conferir (frase fixa, sem dado do contribuinte)


class Checklist(_Modelo):
    dossie: str
    ano_calendario: int | None
    itens: tuple[ItemChecklist, ...]

    @property
    def faltando(self) -> tuple[ItemChecklist, ...]:
        return tuple(i for i in self.itens if i.situacao == "faltando")


def _status(status: Iterable[str]) -> tuple[StatusGrafo1, ...]:
    presentes = set(status)
    ordem: tuple[StatusGrafo1, ...] = ("aprovado", "proposto", "rejeitado")
    return tuple(s for s in ordem if s in presentes)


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


SEM_ANO = "dossiê sem ano-calendário: não dá para saber o que é do ano"
SEM_REGRA = "condição do EXIGE sem regra no código: confira se ela ocorreu no ano"


def _patrimonio(linhas: list[Any]) -> list[ItemChecklist]:
    saida: list[ItemChecklist] = []
    for item_id, item in sorted(exigencias.agrupar(linhas).items()):
        for nome, grupo in sorted(item.grupos.items()):
            motivo: str | None = None
            if item.ano is None:
                # sem o ano, os movimentos do ano não existem: a condição anual não se decide
                gatilhos: list[str] | None = [] if grupo.condicao is None else None
                situacao: Situacao = "a_conferir"
                motivo = SEM_ANO
            else:
                gatilhos = _gatilhos(grupo, item)
            exigido = None if gatilhos is None else (grupo.condicao is None or bool(gatilhos))
            if item.ano is not None:
                situacao = _situacao(grupo, exigido)
                motivo = SEM_REGRA if situacao == "a_conferir" else None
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
                    motivo=motivo,
                )
            )
    return saida


V03_SEM_AVALIACAO = "a V03 não avalia o dossiê: rejeitada, ausente ou sem âncora no Grafo 1"
DESFECHO_V03: Mapping[str, tuple[Situacao, str | None]] = {
    "coberta": ("recebido", None),
    "pendente": ("faltando", None),
    "ambigua": ("a_conferir", "há comprovante compatível, mas não se sabe de qual linha é"),
    "sem_valor": ("a_conferir", "linha da relação sem valor total legível"),
    "fora_da_v03": ("a_conferir", "código de receita fora dos códigos da V03"),
}
SEM_COBERTURA = "a {codigo} não informa a cobertura por linha: confira o informe da fonte"
SEM_REGRA_ECAC = "a {codigo} ainda não está no Verificador: confira o documento"


def _linha_ecac(fato_id: str, natureza: str) -> str:
    """A linha do relatório: o 13º (``linha-NN-13o``) é da mesma fonte que ``linha-NN``."""
    return fato_id.removesuffix(SUFIXO_13O) if natureza == "rendimento_exclusivo_pj" else fato_id


async def _ecac(leitor: LeitorGrafo, dossie: str, resolver: Resolvedor) -> list[ItemChecklist]:
    fatos = await leitor.read(
        CONSULTA_ECAC, {"dossie": dossie, "naturezas": sorted(ECAC)}, timeout_s=10.0
    )
    linhas: dict[str, list[Any]] = {}
    for f in fatos:
        linhas.setdefault(_linha_ecac(str(f["id"]), str(f["natureza"])), []).append(f)
    codigos = sorted({ECAC[str(f["natureza"])][0] for f in fatos})
    darfs = await v03.conferir(leitor, dossie) if "V03" in codigos else None
    conferencias = darfs.por_alvo() if darfs is not None else {}
    achados: dict[str, dict[str, Achado] | None] = {}
    for codigo in codigos:
        regra = REGRAS.get(codigo) if codigo != "V03" else None
        achados[codigo] = (
            {a.alvo: a for a in await regra.avaliar(leitor, dossie)} if regra else None
        )
    tipos = {c: sorted({t for v, t in ECAC.values() if v == c}) for c in codigos}
    if darfs is not None:
        tipos["V03"] = list(darfs.tipos)  # os que a V03 CONFRONTA de fato
    refs_base = {
        c: (f"Verificacao:{c}", *(f"TipoDocumento:{t}" for t in ts)) for c, ts in tipos.items()
    }
    normativas = sorted({r for refs in refs_base.values() for r in refs_normativas(refs)})
    status = await resolver(leitor, normativas, 10.0) if normativas else {}

    saida: list[ItemChecklist] = []
    for _, grupo in sorted(linhas.items()):
        grupo.sort(key=lambda f: (str(f["natureza"]) not in _PRINCIPAL, str(f["id"])))
        principal = grupo[0]
        natureza = str(principal["natureza"])
        codigo, tipo_documento = ECAC[natureza]
        alvos = [f"FatoFiscal:{f['id']}" for f in grupo]
        documentos = {f"Documento:{f['documento']}" for f in grupo if f["documento"]}
        refs = list(refs_base[codigo])
        estados = [status.get(r, PROPOSTO) for r in refs_normativas(refs)]
        motivo: str | None = None
        if codigo == "V03":
            conferencia = conferencias.get(alvos[0])
            if darfs is None or conferencia is None:
                situacao: Situacao = "a_conferir"
                motivo = V03_SEM_AVALIACAO
            else:
                situacao, motivo = DESFECHO_V03[conferencia.desfecho]
                documentos |= set(conferencia.documentos)
                refs += [f"FatoFiscal:{c.id}" for c in conferencia.comprovantes]
                estados += [darfs.status_verificacao, *darfs.status]
        else:
            por_alvo = achados[codigo]
            achado = next((por_alvo[a] for a in alvos if por_alvo and a in por_alvo), None)
            if por_alvo is None:
                situacao, motivo = "a_conferir", SEM_REGRA_ECAC.format(codigo=codigo)
            elif achado is not None and achado.situacao == "pendente":
                situacao = "faltando"
            else:
                situacao, motivo = "a_conferir", SEM_COBERTURA.format(codigo=codigo)
            if achado is not None:
                documentos |= set(achado.documentos)
                estados += list(achado.status_grafo1)
        saida.append(
            ItemChecklist(
                origem="ecac",
                alvo=alvos[0],
                tipo=natureza,
                grupo=None,
                condicao=None,
                exigido=True,
                tipos_aceitos=(tipo_documento,),
                situacao=situacao,
                documentos=tuple(sorted(documentos)),
                refs=(*refs, *alvos[1:]),
                status_grafo1=_status(estados),
                motivo=motivo,
            )
        )
    return saida


async def montar(
    leitor: LeitorGrafo, dossie: str, *, resolver: Resolvedor = status_normativo
) -> Checklist:
    """O checklist do dossiê: patrimônio (EXIGE) e e-CAC, em ordem estável. Levanta
    ``DossieInexistenteError`` se o dossiê não está no Grafo 2. ``resolver``: o status das
    refs do Grafo 1 (o do motor; ref ausente conta como proposta)."""
    dossies = await leitor.read(consultas.DOSSIE, {"dossie": dossie}, timeout_s=10.0)
    if not dossies:
        raise DossieInexistenteError(dossie)
    bruto = dossies[0]["ano_calendario"]
    ano = bruto if isinstance(bruto, int) and not isinstance(bruto, bool) else None
    linhas = list(await leitor.read(CONSULTA_ITENS, {"dossie": dossie}, timeout_s=10.0))
    itens = [*_patrimonio(linhas), *await _ecac(leitor, dossie, resolver)]
    return Checklist(dossie=dossie, ano_calendario=ano, itens=tuple(itens))


__all__ = ["CONSULTA_ECAC", "CONSULTA_ITENS", "ECAC", "Checklist", "ItemChecklist", "montar"]
