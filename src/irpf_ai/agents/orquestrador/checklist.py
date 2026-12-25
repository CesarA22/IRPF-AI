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
  - Fonte: a fonte esperada e a cobertura da V01 (``regras.fontes``: CNPJ + ano + pessoa, as
    linhas da mesma fonte juntas, o 13º sozinho também é fonte). Coberta por informe vira
    ``recebido``, citando o informe; pendente, ``faltando``; em dúvida, de outro ano, sem CNPJ
    ou com a V01 rejeitada, ``a_conferir`` com o motivo.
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
from irpf_ai.checks.verificador.contrato import LeitorGrafo, StatusGrafo1
from irpf_ai.checks.verificador.motor import (
    PROPOSTO,
    REJEITADO,
    DossieInexistenteError,
    refs_normativas,
    status_normativo,
)
from irpf_ai.checks.verificador.regras import exigencias, fontes, v01, v03
from irpf_ai.checks.verificador.regras.grafo1 import status_da_verificacao
from irpf_ai.checks.verificador.regras.v04 import CONDICOES

Situacao = Literal["recebido", "faltando", "outro_ano", "sem_ano", "nao_exigido", "a_conferir"]
Origem = Literal["patrimonio", "ecac"]

# Natureza da linha do e-CAC → (verificação que confere, tipo de documento esperado). O 13º
# sozinho também pede o informe da fonte (a linha do relatório pode não ter tributável).
ECAC: Mapping[str, tuple[str, str]] = {
    fontes.TRIBUTAVEL: ("V01", fontes.INFORME),
    fontes.EXCLUSIVO: ("V01", fontes.INFORME),
    "imposto_pago_darf": ("V03", "TD-DARF"),
}
DARF = "TD-DARF"  # o comprovante esperado quando a V03 não diz quais tipos confronta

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
    # o comprovante é do mesmo pagamento (valor e data), com outro código ou período: veio. Só
    # a diferença é descrita; se ela vira apontamento é decisão do motor (o vínculo da V10 pode
    # estar proposto ou rejeitado)
    "redarf": (
        "recebido",
        "comprovante do mesmo pagamento (valor e data) com código ou período diferente do da"
        " relação",
    ),
}
V01_SEM_AVALIACAO = "a V01 não avalia as fontes: rejeitada no Grafo 1 (ou um vínculo dela)"
FONTE_FORA_DO_ANO = "fonte de outro ano-calendário ou dossiê sem ano: o período é da V11"
FONTE_SEM_CHAVE = (
    "linha do relatório sem CNPJ legível ou fora de um relatório de fontes do dossiê:"
    " confira a fonte"
)


def _linha_ecac(fato_id: str, natureza: str) -> str:
    """A linha do relatório: o 13º (``linha-NN-13o``) é da mesma fonte que ``linha-NN``."""
    return fato_id.removesuffix(SUFIXO_13O) if natureza == fontes.EXCLUSIVO else fato_id


def _linha(
    alvo: str,
    tipo: str,
    situacao: Situacao,
    documentos: Iterable[str],
    refs: Iterable[str],
    estados: Iterable[str],
    motivo: str | None,
) -> ItemChecklist:
    return ItemChecklist(
        origem="ecac",
        alvo=alvo,
        tipo=tipo,
        grupo=None,
        condicao=None,
        exigido=True,
        tipos_aceitos=(ECAC[tipo][1],),
        situacao=situacao,
        documentos=tuple(sorted(set(documentos))),
        refs=tuple(dict.fromkeys(refs)),
        status_grafo1=_status(estados),
        motivo=motivo,
    )


async def _darfs(
    leitor: LeitorGrafo, dossie: str, fatos: list[Any], resolver: Resolvedor
) -> list[ItemChecklist]:
    """As linhas da relação de DARFs pelo casamento da própria V03 (``v03.conferir``)."""
    if not fatos:
        return []
    avaliacao = await v03.conferir(leitor, dossie)
    # a relação do e-CAC e os comprovantes: com a V03 sem avaliação, o status dos tipos e dos
    # CONFRONTA continua na linha (Coruja, #173), como na V01
    tipos = (v03.RELACAO, *(avaliacao.tipos if avaliacao is not None else (DARF,)))
    base = ("Verificacao:V03", *(f"TipoDocumento:{t}" for t in tipos))
    status = await resolver(leitor, refs_normativas(base), 10.0)
    confronta = await status_da_verificacao(leitor, "V03", tipos)  # ausente = proposto
    estados = [*(status.get(r, PROPOSTO) for r in refs_normativas(base)), *confronta]
    conferencias = avaliacao.por_alvo() if avaliacao is not None else {}
    saida: list[ItemChecklist] = []
    for f in fatos:
        alvo = f"FatoFiscal:{f['id']}"
        documentos = [f"Documento:{f['documento']}"] if f["documento"] else []
        c = conferencias.get(alvo)
        if avaliacao is None or c is None:
            saida.append(_linha(alvo, str(f["natureza"]), "a_conferir", documentos, base,
                                estados, V03_SEM_AVALIACAO))  # fmt: skip
            continue
        situacao, motivo = DESFECHO_V03[c.desfecho]
        refs = [*base, *(f"FatoFiscal:{x.id}" for x in c.comprovantes)]
        saida.append(
            _linha(alvo, str(f["natureza"]), situacao, [*documentos, *c.documentos], refs,
                   [*estados, avaliacao.status_verificacao, *avaliacao.status], motivo)
        )  # fmt: skip
    return saida


async def _fontes(
    leitor: LeitorGrafo, dossie: str, fatos: list[Any], resolver: Resolvedor
) -> list[ItemChecklist]:
    """As fontes do relatório pela fonte esperada e pela cobertura da V01 (``regras.fontes``),
    sem refazê-las: recebido só com informe que cobre a fonte, citado."""
    if not fatos:
        return []
    dados = fontes.ler(
        await leitor.read(fontes.CONSULTA, {"dossie": dossie, **fontes.PARAMETROS}, timeout_s=10.0)
    )
    base = ("Verificacao:V01", *(f"TipoDocumento:{t}" for t in fontes.TIPOS))
    status = await resolver(leitor, refs_normativas(base), 10.0)
    confronta = await status_da_verificacao(leitor, v01.CODIGO, fontes.TIPOS)
    estados = [*(status.get(r, PROPOSTO) for r in refs_normativas(base)), *confronta]
    rejeitada = REJEITADO in estados
    esperadas = dados.esperadas if dados is not None else []
    achados = (
        {a.alvo: a for a in v01.avaliar_dados(dados, dossie, _status(estados))}
        if dados is not None and not rejeitada
        else {}
    )
    saida: list[ItemChecklist] = []
    vistos: set[str] = set()
    for esperada in esperadas:
        vistos |= {f.id for f in esperada.fatos}
        alvo = esperada.alvo
        documentos = list(esperada.documentos)
        refs = [*base, *(f.ref for f in sorted(esperada.fatos, key=lambda f: f.id) if f != alvo)]
        achado = achados.get(alvo.ref)
        motivo: str | None = None
        if dados is None or rejeitada:
            situacao: Situacao = "a_conferir"
            motivo = V01_SEM_AVALIACAO
        elif not dados.do_ano(esperada):
            situacao, motivo = "a_conferir", FONTE_FORA_DO_ANO
        elif cobrem := dados.cobrem(esperada):
            situacao = "recebido"
            documentos += [i.ref for i in cobrem]
        elif achado is not None and achado.situacao == "pendente":
            situacao = "faltando"
        else:
            situacao = "a_conferir"
            motivo = achado.motivo if achado is not None else v01.EM_DUVIDA
        if achado is not None:
            documentos += list(achado.documentos)
        saida.append(
            _linha(alvo.ref, alvo.natureza, situacao, documentos, refs,
                   [*estados, *(achado.status_grafo1 if achado else ())], motivo)
        )  # fmt: skip
    restantes: dict[str, list[Any]] = {}
    for f in fatos:
        if str(f["id"]) not in vistos:
            restantes.setdefault(_linha_ecac(str(f["id"]), str(f["natureza"])), []).append(f)
    for _, grupo in sorted(restantes.items()):
        grupo.sort(key=lambda f: (str(f["natureza"]) != fontes.TRIBUTAVEL, str(f["id"])))
        alvos = [f"FatoFiscal:{f['id']}" for f in grupo]
        documentos = [f"Documento:{f['documento']}" for f in grupo if f["documento"]]
        saida.append(
            _linha(alvos[0], str(grupo[0]["natureza"]), "a_conferir", documentos,
                   [*base, *alvos[1:]], estados, FONTE_SEM_CHAVE)
        )  # fmt: skip
    return saida


async def _ecac(leitor: LeitorGrafo, dossie: str, resolver: Resolvedor) -> list[ItemChecklist]:
    fatos = list(
        await leitor.read(
            CONSULTA_ECAC, {"dossie": dossie, "naturezas": sorted(ECAC)}, timeout_s=10.0
        )
    )
    darfs = [f for f in fatos if ECAC[str(f["natureza"])][0] == "V03"]
    das_fontes = [f for f in fatos if ECAC[str(f["natureza"])][0] == "V01"]
    itens = [
        *await _fontes(leitor, dossie, das_fontes, resolver),
        *await _darfs(leitor, dossie, darfs, resolver),
    ]
    return sorted(itens, key=lambda i: i.alvo)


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
