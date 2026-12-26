"""Coleta educada das páginas públicas da Receita: allowlist, robots.txt, intervalo e snapshot."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlsplit

import httpx
import structlog
from pydantic import BaseModel

from irpf_ai.pipelines.coleta.robots import Robots
from irpf_ai.pipelines.comum import (
    agora,
    escrever_jsonl,
    ler_jsonl,
    sha256_bytes,
    sha256_texto,
    slugificar,
)
from irpf_ai.pipelines.config import ConfigColeta, ConfigFontes
from irpf_ai.pipelines.extracao.html import limpar_pagina, links_html, normalizar_url

log = structlog.get_logger(__name__)

ARQUIVO_CAPTURAS = "capturas.jsonl"
_MAX_REDIRECIONAMENTOS = 5


class Captura(BaseModel):
    """Registro de uma URL buscada; ``arquivo`` é relativo ao diretório do snapshot."""

    url: str
    url_final: str
    status: int
    content_type: str = ""
    sha256: str = ""
    # Hash do texto limpo: páginas com HTML diferente e mesmo conteúdo são duplicatas.
    hash_conteudo: str = ""
    tamanho: int = 0
    capturado_em: datetime
    arquivo: str = ""
    tipo: Literal["pagina", "perguntao"]
    profundidade: int = 0
    duplicata_de: str | None = None
    erro: str | None = None


@dataclass
class Resposta:
    url_final: str
    status: int
    content_type: str
    corpo: bytes


@dataclass
class Relogio:
    agora: Callable[[], float] = time.monotonic
    dormir: Callable[[float], None] = time.sleep


class ForaDaPoliticaError(Exception):
    """URL fora da allowlist ou do escopo, ou bloqueada pelo robots.txt."""


def _deve_seguir(url: str, prefixos: Sequence[str]) -> bool:
    return any(url.startswith(p) or url + "/" == p for p in prefixos)


@dataclass(frozen=True)
class Escopo:
    """URLs de conteúdo autorizadas: exatas (sementes, Perguntão) ou sob um prefixo."""

    exatas: frozenset[str]
    prefixos: tuple[str, ...]

    @classmethod
    def da_config(cls, config: ConfigFontes) -> Escopo:
        rc = config.receita
        exatas = {normalizar_url(u) for u in [*rc.sementes, config.perguntao.url]}
        return cls(exatas=frozenset(exatas), prefixos=tuple(rc.prefixos_seguir))

    def contem(self, url: str) -> bool:
        n = normalizar_url(url)
        return n in self.exatas or _deve_seguir(n, self.prefixos)


_BLOQUEIA_TUDO = "User-agent: *\nDisallow: /"


@dataclass
class BuscadorEducado:
    """Faz GET respeitando allowlist, escopo, robots.txt e intervalo mínimo por host.

    A política completa (host, raiz e escopo) vale para cada salto de redirecionamento.
    """

    cliente: httpx.Client
    cfg: ConfigColeta
    escopo: Escopo
    relogio: Relogio = field(default_factory=Relogio)
    _robots: dict[str, Robots] = field(default_factory=dict)
    _ultima: dict[str, float] = field(default_factory=dict)
    requisicoes: int = 0

    def _host_permitido(self, url: str) -> bool:
        p = urlsplit(url)
        return p.scheme == "https" and p.netloc.lower() in self.cfg.hosts_permitidos

    def permitido_pela_politica(self, url: str) -> bool:
        return (
            self._host_permitido(url)
            and urlsplit(url).path.startswith(self.cfg.caminho_raiz_permitido)
            and self.escopo.contem(url)
        )

    def _esperar(self, host: str) -> None:
        intervalo = self.cfg.intervalo_min_s
        robots = self._robots.get(host)
        if robots and robots.crawl_delay:
            intervalo = max(intervalo, robots.crawl_delay)
        ultima = self._ultima.get(host)
        if ultima is not None:
            falta = intervalo - (self.relogio.agora() - ultima)
            if falta > 0:
                self.relogio.dormir(falta)
        self._ultima[host] = self.relogio.agora()

    def _get(self, url: str) -> httpx.Response:
        self._esperar(urlsplit(url).netloc.lower())
        self.requisicoes += 1
        return self.cliente.get(url, follow_redirects=False, timeout=self.cfg.timeout_s)

    def robots(self, host: str) -> Robots:
        if host not in self._robots:
            self._robots[host] = self._baixar_robots(host)
        return self._robots[host]

    def _baixar_robots(self, host: str) -> Robots:
        """RFC 9309: segue até 5 redirecionamentos e aplica as regras à origem.

        Destino fora dos hosts permitidos, redirecionamentos demais, erro de rede ou 5xx
        bloqueiam a origem inteira; 4xx libera.
        """
        bloqueio = Robots.interpretar(_BLOQUEIA_TUDO, self.cfg.user_agent)
        url = f"https://{host}/robots.txt"
        for _ in range(_MAX_REDIRECIONAMENTOS + 1):
            if not self._host_permitido(url):
                log.warning("coleta.robots_fora_da_politica", host=host, destino=url)
                return bloqueio
            try:
                r = self._get(url)
            except httpx.HTTPError as e:
                log.warning("coleta.robots_indisponivel", host=host, erro=type(e).__name__)
                return bloqueio
            if r.is_redirect and "location" in r.headers:
                url = urljoin(url, r.headers["location"])
                continue
            if r.status_code >= 500:
                return bloqueio
            if r.status_code >= 400:
                return Robots.permitir_tudo()
            return Robots.interpretar(r.text, self.cfg.user_agent)
        log.warning("coleta.robots_redirecionamentos_demais", host=host)
        return bloqueio

    def buscar(self, url: str) -> Resposta:
        atual = url
        for _ in range(_MAX_REDIRECIONAMENTOS + 1):
            if not self.permitido_pela_politica(atual):
                raise ForaDaPoliticaError(f"fora da allowlist ou do escopo: {atual}")
            if not self.robots(urlsplit(atual).netloc.lower()).permite(atual):
                raise ForaDaPoliticaError(f"bloqueada pelo robots.txt: {atual}")
            r = self._get(atual)
            if r.is_redirect and "location" in r.headers:
                atual = urljoin(atual, r.headers["location"])
                continue
            return Resposta(
                url_final=atual,
                status=r.status_code,
                content_type=r.headers.get("content-type", ""),
                corpo=r.content,
            )
        raise ForaDaPoliticaError(f"redirecionamentos demais: {url}")


def novo_cliente(cfg: ConfigColeta) -> httpx.Client:
    return httpx.Client(headers={"User-Agent": cfg.user_agent, "Accept-Language": "pt-BR"})


def _nome_arquivo(url: str, base: str) -> str:
    """Nome legível + hash da URL: URLs diferentes nunca compartilham arquivo."""
    rel = url[len(base) :] if url.startswith(base) else urlsplit(url).path
    legivel = "__".join(slugificar(p) for p in rel.strip("/").split("/") if p) or "indice"
    return f"{legivel}-{sha256_texto(url)[:10]}"


def _captura_valida(destino: Path, c: Captura) -> bool:
    arquivo = destino / c.arquivo
    return (
        c.status == 200
        and bool(c.arquivo)
        and arquivo.is_file()
        and sha256_bytes(arquivo.read_bytes()) == c.sha256
    )


def coletar(
    config: ConfigFontes,
    destino: Path,
    buscador: BuscadorEducado,
    *,
    max_paginas: int | None = None,
    incluir_perguntao: bool = True,
    reusar: bool = True,
) -> list[Captura]:
    """Baixa sementes, subpáginas permitidas e o Perguntão para ``destino`` (um snapshot datado).

    Com ``reusar``, URLs já capturadas neste snapshot (arquivo presente e hash conferido) não
    são buscadas de novo. Uma coleta parcial (``max_paginas`` ou sem Perguntão) preserva as
    capturas válidas que ficaram fora do recorte, para não encolher o snapshot.
    """
    previas: dict[str, Captura] = {}
    if (destino / ARQUIVO_CAPTURAS).exists():
        for c in ler_jsonl(destino / ARQUIVO_CAPTURAS, Captura):
            if _captura_valida(destino, c):
                previas[c.url] = c
    anteriores = previas if reusar else {}
    parcial = max_paginas is not None or not incluir_perguntao

    rc = config.receita
    base = normalizar_url(rc.base_preenchimento) + "/"
    capturas: list[Captura] = []
    fila: deque[tuple[str, int]] = deque((normalizar_url(u), 0) for u in rc.sementes)
    vistos: set[str] = {u for u, _ in fila}

    while fila and (max_paginas is None or len(capturas) < max_paginas):
        url, prof = fila.popleft()
        corpo: bytes | None
        if url in anteriores and anteriores[url].tipo == "pagina":
            cap = anteriores[url]
            corpo = (destino / cap.arquivo).read_bytes()
            if not cap.hash_conteudo:  # snapshot de versão anterior do coletor
                html = corpo.decode("utf-8", errors="replace")
                cap.hash_conteudo = sha256_texto(limpar_pagina(html, url).texto_limpo())
        else:
            cap, corpo = _buscar_pagina(buscador, url, prof, destino, base)
        capturas.append(cap)
        # Links saem também de páginas com texto duplicado: o texto pode ser igual e os
        # destinos não (dois "Detalhes" para itens diferentes).
        if cap.status != 200 or prof >= rc.profundidade_max or corpo is None:
            continue
        for link in links_html(corpo.decode("utf-8", errors="replace"), cap.url_final):
            if link not in vistos and _deve_seguir(link, rc.prefixos_seguir):
                vistos.add(link)
                fila.append((link, prof + 1))

    if incluir_perguntao:
        url = config.perguntao.url
        if url in anteriores:
            capturas.append(anteriores[url])
        else:
            capturas.append(_buscar_arquivo(buscador, url, destino))

    if parcial:
        feitas = {c.url for c in capturas}
        capturas.extend(c for u, c in previas.items() if u not in feitas)

    # Sobre o manifesto final: uma captura preservada pode ter deixado de ser duplicata.
    marcar_duplicatas(capturas)
    escrever_jsonl(destino / ARQUIVO_CAPTURAS, capturas)
    return capturas


def marcar_duplicatas(capturas: Iterable[Captura]) -> None:
    """Recalcula ``duplicata_de``: páginas com o mesmo texto limpo apontam para a primeira.

    Só páginas com status 200; a chave é ``hash_conteudo`` (ou ``sha256`` em snapshot antigo).
    """
    canonica: dict[str, str] = {}
    for c in capturas:
        c.duplicata_de = None
        chave = c.hash_conteudo or c.sha256
        if c.tipo != "pagina" or c.status != 200 or not chave:
            continue
        if chave in canonica and canonica[chave] != c.url:
            c.duplicata_de = canonica[chave]
        else:
            canonica.setdefault(chave, c.url)


def _buscar_pagina(
    buscador: BuscadorEducado, url: str, prof: int, destino: Path, base: str
) -> tuple[Captura, bytes | None]:
    momento = agora()
    try:
        r = buscador.buscar(url)
    except (ForaDaPoliticaError, httpx.HTTPError) as e:
        log.warning("coleta.falha", url=url, erro=str(e))
        return Captura(
            url=url,
            url_final=url,
            status=0,
            capturado_em=momento,
            tipo="pagina",
            profundidade=prof,
            erro=str(e),
        ), None
    cap = Captura(
        url=url,
        url_final=r.url_final,
        status=r.status,
        content_type=r.content_type,
        capturado_em=momento,
        tipo="pagina",
        profundidade=prof,
    )
    if r.status != 200 or "html" not in r.content_type:
        cap.erro = f"HTTP {r.status}" if r.status != 200 else f"conteúdo não HTML: {r.content_type}"
        return cap, None
    nome = _nome_arquivo(url, base)
    cap.arquivo = f"paginas/{nome}.html"
    cap.sha256 = sha256_bytes(r.corpo)
    cap.tamanho = len(r.corpo)
    caminho = destino / cap.arquivo
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(r.corpo)
    pagina = limpar_pagina(r.corpo.decode("utf-8", errors="replace"), url)
    cap.hash_conteudo = sha256_texto(pagina.texto_limpo())
    caminho.with_suffix(".md").write_text(pagina.markdown(), encoding="utf-8")
    log.info("coleta.pagina", url=url, profundidade=prof, bytes=cap.tamanho)
    return cap, r.corpo


def _buscar_arquivo(buscador: BuscadorEducado, url: str, destino: Path) -> Captura:
    momento = agora()
    try:
        r = buscador.buscar(url)
    except (ForaDaPoliticaError, httpx.HTTPError) as e:
        log.warning("coleta.falha", url=url, erro=str(e))
        return Captura(
            url=url, url_final=url, status=0, capturado_em=momento, tipo="perguntao", erro=str(e)
        )
    cap = Captura(
        url=url,
        url_final=r.url_final,
        status=r.status,
        content_type=r.content_type,
        capturado_em=momento,
        tipo="perguntao",
    )
    if r.status != 200 or not r.corpo.startswith(b"%PDF"):
        cap.erro = f"HTTP {r.status}" if r.status != 200 else "resposta não é PDF"
        return cap
    cap.arquivo = "perguntao/" + urlsplit(url).path.rsplit("/", 1)[-1]
    cap.sha256 = sha256_bytes(r.corpo)
    cap.tamanho = len(r.corpo)
    (destino / cap.arquivo).parent.mkdir(parents=True, exist_ok=True)
    (destino / cap.arquivo).write_bytes(r.corpo)
    log.info("coleta.perguntao", url=url, bytes=cap.tamanho)
    return cap
