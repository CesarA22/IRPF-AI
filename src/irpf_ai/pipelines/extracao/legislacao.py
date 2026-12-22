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
_ART = re.compile(rf"^Art\.\s*(\d+){_ORD}(?:\s*-\s*([A-Z]))?\s*[.\-\u2013\u2014]?\s*(.*)$")
_PAR = re.compile(rf"^§\s*(\d+){_ORD}(?:\s*-\s*([A-Z]))?\s*[.\-\u2013\u2014]?\s*(.*)$")
_PAR_UNICO = re.compile(r"^Par[aá]grafo [uú]nico\s*[.\-\u2013\u2014]?\s*(.*)$", re.IGNORECASE)
_INC = re.compile(r"^([IVXLC]+)(?:\s*-\s*([A-Z]))?\s*[-\u2013\u2014]\s*(.*)$")
_ALI = re.compile(r"^([a-z])\)\s*(.*)$")
_ANOTACAO = re.compile(
    r"\((Reda[cç][aã]o dada|Inclu[ií]d[oa]|Acrescentad[oa]|Revogad[oa])\s+pel[ao]\s+"
    r"(?:Lei|Medida Provis[oó]ria|Lei Complementar)[^)]*?n[ºo°.]*\s*([\d.]+)[^)]*?(\d{4})\)",
    re.IGNORECASE,
)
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
    for m in _ANOTACAO.finditer(texto):
        palavra = m.group(1).lower()
        tipo: Literal["redacao", "inclusao", "revogacao"] = (
            "revogacao"
            if palavra.startswith("revogad")
            else "redacao"
            if palavra.startswith("reda")
            else "inclusao"
        )
        saida.append(Anotacao(tipo, m.group(2).replace(".", ""), int(m.group(3))))
    return saida


def _riscado(p: Tag) -> bool:
    """Parágrafo cujo texto (fora das anotações) está todo dentro de strike/s/del."""
    total = _ESPACO.sub(" ", p.get_text(" ")).strip()
    riscado = " ".join(
        _ESPACO.sub(" ", x.get_text(" ")).strip() for x in p.find_all(["strike", "s", "del"])
    )
    sem_anotacao = _ANOTACAO.sub("", total).strip()
    return bool(riscado) and len(riscado) >= 0.8 * len(sem_anotacao)


def _paragrafos(html: bytes | str) -> list[tuple[str, bool]]:
    sopa = BeautifulSoup(html, "html.parser")
    for lixo in sopa(["script", "style", "head"]):
        lixo.decompose()
    saida = []
    for p in sopa.find_all("p"):
        texto = _ESPACO.sub(" ", p.get_text(" ")).strip()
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


def dispositivos(html: bytes | str, urn_lei: str, rotulo_lei: str) -> list[Dispositivo]:
    """Dispositivos de uma lei, com redações anteriores e revogados marcados."""
    por_frag: dict[str, list[_Bruto]] = {}
    for b in _brutos(_paragrafos(html), rotulo_lei):
        por_frag.setdefault(b.fragmento, []).append(b)
    saida: list[Dispositivo] = []
    for frag, versoes in por_frag.items():
        urn = f"{urn_lei}!{frag}"
        atuais = [v for v in versoes if not v.riscado]
        anteriores = [v for v in versoes if v.riscado]
        nova = atuais[-1] if atuais else None
        ano_nova = next(
            (a.ano for a in (nova.anotacoes if nova else []) if a.tipo in ("redacao", "inclusao")),
            None,
        )
        for n, v in enumerate(anteriores, start=1):
            revogacao = next((a.ano for a in v.anotacoes if a.tipo == "revogacao"), None)
            if nova is None and n == len(anteriores):  # riscado sem nova redação: revogado
                saida.append(
                    Dispositivo(
                        urn,
                        v.referencia,
                        v.texto,
                        "revogado",
                        v.ordem,
                        v.anotacoes,
                        None,
                        revogacao or ano_nova,
                    )
                )
            else:
                saida.append(
                    Dispositivo(
                        f"{urn}@redacao{n}",
                        f"{v.referencia} (redação anterior)",
                        v.texto,
                        "redacao_anterior",
                        v.ordem,
                        v.anotacoes,
                        None,
                        ano_nova or revogacao,
                    )
                )
        if nova is not None:
            revogacao = next((a.ano for a in nova.anotacoes if a.tipo == "revogacao"), None)
            situacao: Situacao = "revogado" if revogacao else "vigente"
            saida.append(
                Dispositivo(
                    urn,
                    nova.referencia,
                    nova.texto,
                    situacao,
                    nova.ordem,
                    nova.anotacoes,
                    ano_inicio=ano_nova + 1 if ano_nova and not revogacao else None,
                    ano_fim=revogacao,
                )
            )
    return sorted(saida, key=lambda d: (d.ordem, d.urn))
