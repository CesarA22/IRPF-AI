"""Texto compilado de lei (formato do planalto.gov.br) → Dispositivos com URN LexML (#74).

DETERMINÍSTICO, sem LLM. Cada parágrafo HTML é classificado pelo rótulo inicial:
``Art. 6º-A`` (artigo), ``§ 1º``/``Parágrafo único`` (parágrafo), ``II -`` (inciso) e
``a)`` (alínea). O contexto (artigo → parágrafo → inciso) forma a URN LexML do dispositivo:
``urn:lex:br:federal:lei:1995-12-26;9250!art25_par1_inc2_ali1`` (caput ``_cpt``, parágrafo
único ``_par1u``, artigo com letra ``art6-A``).

Redação no texto compilado:
- texto riscado (``<strike>``/``<s>``/``<del>``) seguido de nova redação do mesmo rótulo é
  REDAÇÃO ANTERIOR: vira Dispositivo próprio (``<urn>@redacao<n>``), ``situacao`` =
  ``redacao_anterior``;
- texto riscado sem nova redação é dispositivo REVOGADO (``situacao`` = ``revogado``).
Lei ALTERADORA (ex.: Lei nº 15.270/2025): só os artigos próprios dela viram dispositivo. Os
blocos citados entre aspas (o texto novo de outra lei, de "“" até "”") e as linhas só com
pontos ("Art. 10. ......") ficam de fora; os dispositivos alterados vêm do texto compilado da
lei alterada, ligados pelo ALTERA das anotações (ADR 0005). O parser de lei alteradora, para
normas sem texto compilado, fica para depois.

Anotações ``(Redação dada / Incluído / Revogado pela Lei nº N, de AAAA)`` dão a vigência em
ano-calendário pela anterioridade do imposto de renda: a regra de uma lei de AAAA vale a
partir de AAAA+1 (``ano_inicio``) e a que ela substitui ou revoga vale até AAAA (``ano_fim``).
É aproximação documentada (ADR 0005); a curadoria do escritório corrige onde a lei disser
outra coisa.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from bs4 import BeautifulSoup
from bs4.element import Tag

Situacao = Literal["vigente", "revogado", "redacao_anterior"]

_ESPACO = re.compile(r"\s+")
_ORD = r"(?:º|°|o)?"
_ART = re.compile(rf"^Art\.\s*(\d+){_ORD}(?:-([A-Z])\b)?\s*[.\-\u2013\u2014]?\s*(.*)$")
_PAR = re.compile(rf"^§\s*(\d+){_ORD}(?:-([A-Z])\b)?\s*[.\-\u2013\u2014]?\s*(.*)$")
_PAR_UNICO = re.compile(r"^Par[aá]grafo [uú]nico\s*[.\-\u2013\u2014]?\s*(.*)$", re.IGNORECASE)
_INC = re.compile(r"^([IVXLC]+)(?:-([A-Z])\b)?\s*[-\u2013\u2014]\s*(.*)$")
_ALI = re.compile(r"^([a-z])\)\s*(.*)$")
_ANOTACAO = re.compile(
    r"\((Reda[cç][aã]o dada|Inclu[ií]d[oa]|Acrescentad[oa]|Revogad[oa])\s+pel[ao]\s+"
    r"(?:Lei|Medida Provis[oó]ria|Lei Complementar)[^)]*?n[ºo°.]*\s*([\d.]+)[^)]*?(\d{4})\)",
    re.IGNORECASE,
)
_REVOGADO = re.compile(r"\(\s*Revogad[oa]\b([^)]*)\)", re.IGNORECASE)
_ANO = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
# Ordinal em tag separada (<sup>o</sup>) vira "6 o" no texto. Junta de novo SÓ onde é
# ordinal com certeza: no rótulo ("Art. 6 o", "§ 2 o") e no número de lei ("Lei n o 15.270");
# "Em 2025 o limite" fica como está.
_ORDINAL_ROTULO = re.compile(r"^((?:Art\.|§)\s*\d+)\s+[oº°](?=[\s.\-]|$)")
_ORDINAL_NUMERO = re.compile(r"\b([Nn])\s+[oº°](?=\s*\d)")
_ANTES_DO_SUFIXO = re.compile(r"^((?:Art\.|§)\s*\d+[º°o]?)\s+-(?=[A-Z]\b)")


def normalizar(texto: str) -> str:
    texto = _ESPACO.sub(" ", texto).strip()
    texto = _ORDINAL_ROTULO.sub(r"\1º", texto)
    texto = _ORDINAL_NUMERO.sub(r"\1º", texto)
    return _ANTES_DO_SUFIXO.sub(r"\1-", texto)


_ROMANOS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def romano(s: str) -> int:
    total = 0
    for atual, prox in zip(s, [*s[1:], ""], strict=True):
        v = _ROMANOS[atual]
        total += -v if prox and _ROMANOS[prox] > v else v
    return total


@dataclass(frozen=True)
class Anotacao:
    tipo: Literal["redacao", "inclusao", "revogacao"]
    lei_numero: str  # "15270"
    ano: int


@dataclass
class Dispositivo:
    urn: str
    referencia: str
    texto: str
    situacao: Situacao
    ordem: int
    anotacoes: list[Anotacao] = field(default_factory=list)
    ano_inicio: int | None = None
    ano_fim: int | None = None


@dataclass
class _Bruto:
    fragmento: str
    referencia: str
    texto: str
    riscado: bool
    anotacoes: list[Anotacao]
    ordem: int


def _anotacoes(texto: str) -> list[Anotacao]:
    saida = []
    for m in _REVOGADO.finditer(texto):  # independe de achar número e ano da lei
        ano = _ANO.search(m.group(1))
        numero = re.search(r"(\d[\d.]{2,})", m.group(1))
        saida.append(
            Anotacao(
                "revogacao",
                numero.group(1).replace(".", "") if numero else "",
                int(ano[1]) if ano else 0,
            )
        )
    for m in _ANOTACAO.finditer(texto):
        palavra = m.group(1).lower()
        if palavra.startswith("revogad"):
            continue  # tratada acima
        tipo: Literal["redacao", "inclusao"] = (
            "redacao" if palavra.startswith("reda") else "inclusao"
        )
        saida.append(Anotacao(tipo, m.group(2).replace(".", ""), int(m.group(3))))
    return saida


def _riscado(p: Tag) -> bool:
    """Parágrafo cujo texto (fora das anotações) está todo dentro de strike/s/del.

    Os dois lados são normalizados como o texto do parágrafo (ordinal em tag), senão a
    anotação não é reconhecida e o riscado parece menor do que é (falsa colisão).
    """
    total = normalizar(p.get_text(" "))
    riscado = " ".join(normalizar(x.get_text(" ")) for x in p.find_all(["strike", "s", "del"]))
    sem_anotacao = _REVOGADO.sub("", _ANOTACAO.sub("", total)).strip()
    return bool(riscado) and len(riscado) >= 0.8 * len(sem_anotacao)


_ABRE_CITACAO = re.compile(r'^[“"]')
_MARCA = r"\(\s*(?:NR|AC)\s*\)"  # "(NR)", também "( NR )" quando a marca vem em tag
# Fecho de citação no FIM do parágrafo: aspa depois de pontuação (".”", ". ”", "....” (NR)"),
# aspa seguida da marca ("texto” (NR)") ou aspa sozinha; pontuação final opcional ("(NR).").
# Termo citado no meio do texto ("denominada “Receita”.") não fecha: a aspa vem depois de letra.
_FECHA_CITACAO = re.compile(
    rf"(?:[.;:…)\]]\s*[”\"]\s*(?:{_MARCA})?|[”\"]\s*{_MARCA}|^[”\"])\s*[.;,]?\s*$"
)
# Aspa reta SOZINHA como fecho, com marca e pontuação opcionais ('"', '" (NR)', '" (NR).').
_FECHO_ISOLADO = re.compile(rf'"\s*(?:{_MARCA})?\s*[.;,]?\s*')
_SO_PONTOS = re.compile(r"^(?:(?:Art\.|§)\s*[\w\-ºo°.]+\s*\.?\s*)?[.…\s]{5,}$")


class CitacaoAbertaError(ValueError):
    """Bloco citado sem fecho reconhecido: os artigos próprios depois dele se perderiam. A
    leitura aborta antes de qualquer plano (nada é gravado)."""


def _fora_das_citacoes(paragrafos: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    """Tira os blocos citados (texto de outra lei, numa lei alteradora) e as linhas só com
    pontos. Um bloco abre no parágrafo que começa com aspas e fecha no que termina com o fecho
    (``_FECHA_CITACAO``); pode ocupar um parágrafo só. Nova abertura com o bloco aberto, ou
    bloco aberto no fim da lei, levantam ``CitacaoAbertaError``: nunca se descarta em silêncio
    o que vem depois."""
    saida: list[tuple[str, bool]] = []
    aberta = False
    for texto, riscado in paragrafos:
        if aberta:
            # Parágrafo que começa com aspa, com o bloco aberto: a curva é sempre nova abertura;
            # a reta só fecha se for o delimitador SOZINHO (fullmatch), senão é outro bloco que
            # começou sem o fecho do atual (o fecho no fim dele não fecha este).
            if _ABRE_CITACAO.match(texto):
                if texto.startswith('"') and _FECHO_ISOLADO.fullmatch(texto):
                    aberta = False
                    continue
                raise CitacaoAbertaError("citação aberta antes de fechar a anterior")
            if _FECHA_CITACAO.search(texto):
                aberta = False
            continue
        if _ABRE_CITACAO.match(texto):
            resto = texto[1:]  # bloco de um parágrafo só: o fecho está no mesmo parágrafo
            aberta = not (resto.strip() and _FECHA_CITACAO.search(resto))
            continue
        if _SO_PONTOS.match(texto):
            continue
        saida.append((texto, riscado))
    if aberta:
        raise CitacaoAbertaError("citação sem fecho reconhecido até o fim da lei")
    return saida


def _paragrafos(html: bytes | str) -> list[tuple[str, bool]]:
    sopa = BeautifulSoup(html, "html.parser")
    for lixo in sopa(["script", "style", "head"]):
        lixo.decompose()
    saida = []
    for p in sopa.find_all("p"):
        texto = normalizar(p.get_text(" "))
        if texto:
            saida.append((texto, _riscado(p)))
    return saida


def _brutos(paragrafos: list[tuple[str, bool]], rotulo_lei: str) -> list[_Bruto]:
    art = par = inc = ""
    art_ref = par_ref = inc_ref = ""
    saida: list[_Bruto] = []
    for ordem, (texto, riscado) in enumerate(paragrafos):
        if m := _ART.match(texto):
            sufixo = f"-{m[2]}" if m[2] else ""
            art, par, inc = f"art{m[1]}{sufixo}", "", ""
            art_ref = f"art. {m[1]}{'º' if int(m[1]) < 10 else ''}{sufixo}"
            par_ref = inc_ref = ""
            frag, ref = f"{art}_cpt", f"{rotulo_lei}, {art_ref}"
        elif not art:
            continue  # ementa, preâmbulo, títulos antes do primeiro artigo
        elif m := _PAR_UNICO.match(texto):
            par, inc, par_ref, inc_ref = "par1u", "", "parágrafo único", ""
            frag, ref = f"{art}_{par}", f"{rotulo_lei}, {art_ref}, {par_ref}"
        elif m := _PAR.match(texto):
            sufixo = f"-{m[2]}" if m[2] else ""
            par, inc = f"par{m[1]}{sufixo}", ""
            par_ref, inc_ref = f"§ {m[1]}{'º' if int(m[1]) < 10 else ''}{sufixo}", ""
            frag, ref = f"{art}_{par}", f"{rotulo_lei}, {art_ref}, {par_ref}"
        elif m := _INC.match(texto):
            sufixo = f"-{m[2]}" if m[2] else ""
            inc, inc_ref = f"inc{romano(m[1])}{sufixo}", f"{m[1]}{sufixo}"
            base = f"{art}_{par}" if par else f"{art}_cpt"
            frag = f"{base}_{inc}"
            ref = ", ".join(x for x in (rotulo_lei, art_ref, par_ref, inc_ref) if x)
        elif m := _ALI.match(texto):
            if not inc:
                continue  # alínea fora de inciso: fora do padrão, não citável com segurança
            base = f"{art}_{par}" if par else f"{art}_cpt"
            frag = f"{base}_{inc}_ali{ord(m[1]) - ord('a') + 1}"
            ref = ", ".join(x for x in (rotulo_lei, art_ref, par_ref, inc_ref, m[1]) if x)
        else:
            continue  # títulos, capítulos, seções, assinatura
        saida.append(_Bruto(frag, ref, texto, riscado, _anotacoes(texto), ordem))
    return saida


class ColisaoDeRedacaoError(ValueError):
    """Duas redações vigentes do mesmo rótulo: o texto compilado é ambíguo, nada é gravado."""


def _ano(v: _Bruto | None, tipos: tuple[str, ...]) -> int | None:
    if v is None:
        return None
    return next((a.ano for a in v.anotacoes if a.tipo in tipos and a.ano), None)


def dispositivos(html: bytes | str, urn_lei: str, rotulo_lei: str) -> list[Dispositivo]:
    """Dispositivos de uma lei, com redações anteriores e revogados marcados.

    Linha do tempo por rótulo, na ordem do texto: cada versão começa no ano seguinte à sua
    própria anotação de redação/inclusão e termina no ano da redação seguinte (ou da sua
    revogação).

    O texto compilado às vezes deixa SEM riscar redações já substituídas (Lei nº 9.250/1995:
    a alínea incluída por medida provisória e a da lei de conversão, ambas sem risco). Com mais
    de uma redação não riscada do mesmo rótulo, vale a de anotação mais recente, com
    desempate pela ordem no texto (a lei de conversão vem depois da medida provisória). As
    outras viram redação anterior. Se a vencedora não tem ano de anotação, não há como
    decidir: ``ColisaoDeRedacaoError`` (nada é gravado).
    """
    por_frag: dict[str, list[_Bruto]] = {}
    for b in _brutos(_fora_das_citacoes(_paragrafos(html)), rotulo_lei):
        por_frag.setdefault(b.fragmento, []).append(b)
    saida: list[Dispositivo] = []
    for frag, versoes in por_frag.items():
        urn = f"{urn_lei}!{frag}"
        atuais = [v for v in versoes if not v.riscado]
        if len(atuais) > 1:
            vigente = max(atuais, key=lambda v: (_ano(v, ("redacao", "inclusao")) or 0, v.ordem))
            if not _ano(vigente, ("redacao", "inclusao")):
                raise ColisaoDeRedacaoError(f"{len(atuais)} redações vigentes para {frag}")
            ordenadas = [v for v in versoes if v is not vigente] + [vigente]
        else:
            ordenadas = [v for v in versoes if v.riscado] + atuais
        for i, v in enumerate(ordenadas):
            seguinte = ordenadas[i + 1] if i + 1 < len(ordenadas) else None
            inicio = _ano(v, ("redacao", "inclusao"))
            fim = _ano(seguinte, ("redacao", "inclusao")) or _ano(v, ("revogacao",))
            ultima = seguinte is None
            revogada = any(a.tipo == "revogacao" for a in v.anotacoes)
            situacao: Situacao = (
                "redacao_anterior"
                if not ultima
                else "revogado"
                if revogada or v.riscado
                else "vigente"
            )
            saida.append(
                Dispositivo(
                    urn if ultima else f"{urn}@redacao{i + 1}",
                    v.referencia if ultima else f"{v.referencia} (redação anterior)",
                    v.texto,
                    situacao,
                    v.ordem,
                    v.anotacoes,
                    ano_inicio=inicio + 1 if inicio else None,
                    ano_fim=fim,
                )
            )
    return sorted(saida, key=lambda d: (d.ordem, d.urn))
