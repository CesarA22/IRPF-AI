"""HTML das páginas da Receita (Plone/gov.br) para texto limpo, por seção.

Mantém só o conteúdo (título, descrição e corpo), sem menu, rodapé, botões de
compartilhamento ou scripts. Títulos e âncoras são preservados: cada seção
(delimitada por h2-h4) carrega a âncora que a identifica.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from irpf_ai.pipelines.comum import slugificar

_RUIDO = (
    "script, style, noscript, nav, footer, header, form, button, iframe, svg, img, "
    ".documentActions, .social-links, .share, .portalMessage, .visualClear"
)
_TITULOS = {"h2": 2, "h3": 3, "h4": 4}
_BLOCOS_TEXTO = {"p", "pre", "blockquote", "dt", "dd", "figcaption", "address", "h5", "h6"}


@dataclass
class Secao:
    titulo: str
    nivel: int
    ancora: str
    hierarquia: list[str]
    linhas: list[str] = field(default_factory=list)
    ancoras: list[str] = field(default_factory=list)
    ancoras_titulo: list[str] = field(default_factory=list)
    linhas_navegacao: int = 0

    @property
    def texto(self) -> str:
        return "\n".join(self.linhas).strip()

    @property
    def navegacao(self) -> bool:
        """Seção feita só de links (ex.: "Saiba Mais"): não é conteúdo citável."""
        return bool(self.linhas) and self.linhas_navegacao == len(self.linhas)


@dataclass
class PaginaLimpa:
    url: str
    titulo: str
    descricao: str
    secoes: list[Secao]

    def markdown(self) -> str:
        partes = [f"# {self.titulo}", f"<{self.url}>", self.texto_limpo()]
        return "\n\n".join(p for p in partes if p).strip() + "\n"

    def texto_limpo(self) -> str:
        """Conteúdo sem a URL: base do hash que detecta páginas duplicadas."""
        partes: list[str] = []
        if self.descricao:
            partes.append(self.descricao)
        for s in self.secoes:
            if s.nivel > 1:
                partes.append(f"{'#' * s.nivel} {s.titulo} {{#{s.ancora}}}")
            extras = [a for a in s.ancoras if a != s.ancora]
            if extras:
                partes.append("âncoras: " + " ".join(f"#{a}" for a in extras))
            if s.texto:
                partes.append(s.texto)
        return "\n\n".join(partes).strip()


def _texto(el: Tag | NavigableString) -> str:
    if isinstance(el, NavigableString):
        return re.sub(r"\s+", " ", str(el)).strip()
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


def _ancoras_em(el: Tag) -> list[str]:
    nomes: list[str] = []
    candidatos = [el, *el.find_all(["a", "span", "div", "p", "li", "strong"])]
    for c in candidatos:
        for attr in ("id", "name"):
            v = c.get(attr)
            if isinstance(v, str) and v and not v.startswith("parent-fieldname") and v not in nomes:
                nomes.append(v)
    return nomes


def _so_links(el: Tag) -> bool:
    texto = re.sub(r"[\W_]+", "", el.get_text())
    links = re.sub(r"[\W_]+", "", "".join(a.get_text() for a in el.find_all("a")))
    return bool(texto) and texto == links


class _Evento(NamedTuple):
    tipo: str  # "h" (título) ou "t" (texto)
    nivel: int
    texto: str
    ancoras: list[str]
    navegacao: bool = False


def _eventos(el: Tag) -> Iterator[_Evento]:
    """Percorre o corpo em ordem e emite títulos e linhas de texto."""
    for filho in el.children:
        if isinstance(filho, NavigableString):
            t = _texto(filho)
            if t:
                yield _Evento("t", 0, t, [])
            continue
        if not isinstance(filho, Tag):
            continue
        nome = filho.name
        if nome in _TITULOS:
            yield _Evento("h", _TITULOS[nome], _texto(filho), _ancoras_em(filho))
        elif nome in ("ul", "ol"):
            yield from _lista(filho, 0)
        elif nome == "table":
            for tr in filho.find_all("tr"):
                celulas = [_texto(c) for c in tr.find_all(["th", "td"])]
                if any(celulas):
                    yield _Evento("t", 0, " | ".join(celulas), _ancoras_em(tr), _so_links(tr))
        elif nome in _BLOCOS_TEXTO:
            t, ancoras = _texto(filho), _ancoras_em(filho)
            if t or ancoras:
                yield _Evento("t", 0, t, ancoras, _so_links(filho))
        elif filho.find([*_TITULOS, "p", "ul", "ol", "table", "div"]):
            yield from _eventos(filho)
        else:
            t = _texto(filho)
            ancoras = _ancoras_em(filho)
            if t or ancoras:
                yield _Evento("t", 0, t, ancoras, _so_links(filho))


def _lista(lista: Tag, profundidade: int) -> Iterator[_Evento]:
    marcador = "  " * profundidade + "- "
    for li in lista.find_all("li", recursive=False):
        aninhadas = li.find_all(["ul", "ol"], recursive=False)
        for a in aninhadas:
            a.extract()
        t, ancoras = _texto(li), _ancoras_em(li)
        if t or ancoras:
            yield _Evento("t", 0, marcador + t if t else "", ancoras, _so_links(li))
        for a in aninhadas:
            yield from _lista(a, profundidade + 1)


def limpar_pagina(html: str, url: str) -> PaginaLimpa:
    sopa = BeautifulSoup(html, "html.parser")
    for ruido in sopa.select(_RUIDO):
        ruido.decompose()
    conteudo = sopa.select_one("#content") or sopa.select_one("main") or sopa.body or sopa
    h1 = conteudo.select_one("h1")
    titulo = _texto(h1) if h1 else (_texto(sopa.title) if sopa.title else url)
    desc_el = conteudo.select_one(".documentDescription")
    descricao = _texto(desc_el) if desc_el else ""
    corpo = conteudo.select_one("#content-core") or conteudo
    if corpo is conteudo:
        for el in (h1, desc_el):
            if el is not None:
                el.decompose()

    raiz = Secao(titulo=titulo, nivel=1, ancora="topo", hierarquia=[titulo])
    secoes = [raiz]
    pilha: list[Secao] = [raiz]
    usadas: set[str] = {"topo"}
    soltas: list[str] = []  # âncoras vazias logo antes de um título pertencem a ele
    for tipo, nivel, texto, ancoras, navegacao in _eventos(corpo):
        if tipo == "h":
            while pilha[-1].nivel >= nivel:
                pilha.pop()
            do_titulo = [*soltas, *ancoras]
            soltas = []
            nova = Secao(
                titulo=texto,
                nivel=nivel,
                ancora="",
                hierarquia=[*pilha[-1].hierarquia, texto],
                ancoras=list(dict.fromkeys(do_titulo)),
                ancoras_titulo=do_titulo,
            )
            secoes.append(nova)
            pilha.append(nova)
            continue
        if not texto:
            soltas.extend(ancoras)
            continue
        atual = secoes[-1]
        atual.linhas.append(texto)
        atual.linhas_navegacao += navegacao
        for a in [*soltas, *ancoras]:
            if a not in atual.ancoras:
                atual.ancoras.append(a)
        soltas = []
    for a in soltas:
        if a not in secoes[-1].ancoras:
            secoes[-1].ancoras.append(a)

    for s in secoes[1:]:
        candidata = s.ancoras_titulo[0] if s.ancoras_titulo else slugificar(s.titulo)
        base, n = candidata, 2
        while candidata in usadas:
            candidata, n = f"{base}-{n}", n + 1
        usadas.add(candidata)
        s.ancora = candidata
    return PaginaLimpa(
        url=url,
        titulo=titulo,
        descricao=descricao,
        secoes=[s for s in secoes if s.texto or s.nivel > 1],
    )


def normalizar_url(url: str) -> str:
    """Remove fragmento, query e barra final; mantém esquema e host em minúsculas."""
    p = urlsplit(url)
    caminho = p.path.rstrip("/") or "/"
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), caminho, "", ""))


_EXTENSOES_BINARIAS = re.compile(r"\.(pdf|png|jpe?g|gif|svg|zip|xlsx?|docx?|pptx?|mp4|mp3)$", re.I)


def links_html(html: str, url_base: str) -> list[str]:
    """Links candidatos a página HTML (sem arquivos, visões do Plone nem resolveuid)."""
    sopa = BeautifulSoup(html, "html.parser")
    conteudo = sopa.select_one("#content") or sopa
    vistos: list[str] = []
    for a in conteudo.select("a[href]"):
        href = a.get("href")
        if not isinstance(href, str) or href.startswith(("mailto:", "javascript:", "tel:")):
            continue
        absoluto = normalizar_url(urljoin(url_base, href))
        caminho = urlsplit(absoluto).path
        if "resolveuid" in caminho or "@@" in caminho or caminho.endswith("/view"):
            continue
        if _EXTENSOES_BINARIAS.search(caminho):
            continue
        if absoluto not in vistos:
            vistos.append(absoluto)
    return vistos
