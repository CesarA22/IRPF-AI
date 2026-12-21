from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import httpx
import pytest

from irpf_ai.pipelines.coleta.crawler import (
    ARQUIVO_CAPTURAS,
    BuscadorEducado,
    Captura,
    Escopo,
    ForaDaPoliticaError,
    Relogio,
    coletar,
)
from irpf_ai.pipelines.comum import Unidade, escrever_jsonl, ler_jsonl, sha256_bytes
from irpf_ai.pipelines.config import ConfigFontes
from irpf_ai.pipelines.extracao.receita import extrair_receita
from tests.unit.pipelines.apoio import BASE, PERGUNTAO_URL, perguntao_sintetico

MIR = BASE + "manual-mir"
ROBOTS = "https://www.gov.br/robots.txt"
HTML = {"content-type": "text/html; charset=utf-8"}


def _html(titulo: str, *links: str) -> str:
    anchors = "".join(f'<a href="{u}">{u}</a>' for u in links)
    return (
        f'<html><body><div id="content"><h1>{titulo}</h1><div id="content-core">'
        f"<p>Conteúdo de {titulo}.</p><p>{anchors}</p></div></div></body></html>"
    )


def _paginas() -> dict[str, httpx.Response]:
    return {
        ROBOTS: httpx.Response(200, text="User-agent: *\nDisallow: /*/manual-mir/bloqueada$\n"),
        MIR: httpx.Response(
            200,
            headers=HTML,
            text=_html(
                "Manual",
                MIR + "/patrimonio",
                MIR + "/glossario",
                MIR + "/bloqueada",
                MIR + "/redireciona",
                BASE + "regimes",  # fora de prefixos_seguir
                "https://www.exemplo.com/receitafederal/x",
            ),
        ),
        MIR + "/redireciona": httpx.Response(
            302, headers={"location": "https://www.exemplo.com/x"}
        ),
        MIR + "/patrimonio": httpx.Response(
            200, headers=HTML, text=_html("Patrimônio", MIR + "/patrimonio/bens")
        ),
        MIR + "/patrimonio/bens": httpx.Response(
            200, headers=HTML, text=_html("Bens", MIR + "/patrimonio/bens/neto")
        ),
        MIR + "/patrimonio/bens/neto": httpx.Response(200, headers=HTML, text=_html("Neto")),
        BASE + "limites": httpx.Response(200, headers=HTML, text=_html("Glossário")),
        # HTML diferente (bytes), mesmo conteúdo de limites: é duplicata
        MIR + "/glossario": httpx.Response(
            200, headers=HTML, text=_html("Glossário").replace("<body>", "<body><!-- v2 -->")
        ),
        PERGUNTAO_URL: httpx.Response(
            200, content=perguntao_sintetico(), headers={"content-type": "application/pdf"}
        ),
    }


class FakeRelogio(Relogio):
    def __init__(self) -> None:
        self.t = 100.0
        super().__init__(agora=lambda: self.t, dormir=self._dormir)

    def _dormir(self, s: float) -> None:
        self.t += s


@dataclass
class Site:
    rotas: dict[str, httpx.Response] = field(default_factory=_paginas)
    relogio: FakeRelogio = field(default_factory=FakeRelogio)
    chamadas: list[tuple[float, str]] = field(default_factory=list)

    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.chamadas.append((self.relogio.t, url))
        assert req.headers["user-agent"] == "irpf-ai-poc-coleta/0.1"
        r = self.rotas.get(url)
        return (
            httpx.Response(r.status_code, headers=r.headers, content=r.content)
            if r
            else httpx.Response(404)
        )

    @property
    def urls(self) -> list[str]:
        return [u for _, u in self.chamadas]

    def buscador(self, cfg: ConfigFontes) -> BuscadorEducado:
        cliente = httpx.Client(
            transport=httpx.MockTransport(self.handler),
            headers={"User-Agent": cfg.coleta.user_agent},
        )
        return BuscadorEducado(
            cliente=cliente, cfg=cfg.coleta, escopo=Escopo.da_config(cfg), relogio=self.relogio
        )


@pytest.fixture
def site() -> Site:
    return Site()


def test_coleta_respeita_allowlist_robots_profundidade_e_intervalo(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    caps = coletar(config_fontes, tmp_path, site.buscador(config_fontes))

    urls = site.urls
    assert urls[0] == ROBOTS
    assert urls.count(ROBOTS) == 1
    assert MIR + "/bloqueada" not in urls  # robots.txt
    assert not any("exemplo.com" in u for u in urls)  # domínio e redirecionamento externos
    assert BASE + "regimes" not in urls  # fora dos prefixos a seguir
    assert MIR + "/patrimonio/bens" in urls  # profundidade 2
    assert MIR + "/patrimonio/bens/neto" not in urls  # profundidade 3 > 2
    assert PERGUNTAO_URL in urls
    tempos = [t for t, _ in site.chamadas]
    assert all(b - a >= 1.5 for a, b in pairwise(tempos))

    por_url = {c.url: c for c in caps}
    assert por_url[MIR + "/bloqueada"].status == 0
    assert "robots" in (por_url[MIR + "/bloqueada"].erro or "")
    assert "allowlist" in (por_url[MIR + "/redireciona"].erro or "")
    assert por_url[MIR + "/glossario"].duplicata_de == BASE + "limites"
    assert por_url[MIR + "/patrimonio"].duplicata_de is None
    perg = por_url[PERGUNTAO_URL]
    assert perg.sha256 == sha256_bytes((tmp_path / perg.arquivo).read_bytes())


def test_robots_com_301_e_lido_no_destino_e_aplicado_a_origem(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    site.rotas[ROBOTS] = httpx.Response(301, headers={"location": "/robots-novo.txt"})
    site.rotas["https://www.gov.br/robots-novo.txt"] = httpx.Response(
        200, text="User-agent: *\nDisallow: /receitafederal/\n"
    )
    caps = coletar(config_fontes, tmp_path, site.buscador(config_fontes))
    assert site.urls == [ROBOTS, "https://www.gov.br/robots-novo.txt"]
    assert all(c.status == 0 and "robots" in (c.erro or "") for c in caps)


def test_robots_redirecionado_para_fora_bloqueia_a_origem(
    site: Site, config_fontes: ConfigFontes
) -> None:
    site.rotas[ROBOTS] = httpx.Response(301, headers={"location": "https://cdn.exemplo.com/r.txt"})
    b = site.buscador(config_fontes)
    with pytest.raises(ForaDaPoliticaError, match="robots"):
        b.buscar(MIR)
    assert site.urls == [ROBOTS]


def test_redirecionamento_respeita_o_escopo_da_issue(
    site: Site, config_fontes: ConfigFontes
) -> None:
    noticias = "https://www.gov.br/receitafederal/pt-br/assuntos/noticias/2026/x"
    site.rotas[BASE + "limites"] = httpx.Response(302, headers={"location": noticias})
    site.rotas[noticias] = httpx.Response(200, headers=HTML, text=_html("Notícia"))
    site.rotas[MIR + "/patrimonio"] = httpx.Response(
        302, headers={"location": MIR + "/patrimonio/"}
    )
    b = site.buscador(config_fontes)
    with pytest.raises(ForaDaPoliticaError, match="escopo"):
        b.buscar(BASE + "limites")  # mesmo host e raiz, mas fora da lista
    assert noticias not in site.urls
    site.rotas[MIR + "/patrimonio/"] = httpx.Response(200, headers=HTML, text=_html("Patrimônio"))
    assert b.buscar(MIR + "/patrimonio").status == 200  # destino dentro do prefixo permitido


def test_urls_parecidas_nao_colidem_e_hash_e_conferido(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    site.rotas[MIR] = httpx.Response(
        200, headers=HTML, text=_html("Manual", MIR + "/item-a", MIR + "/item_a")
    )
    site.rotas[MIR + "/item-a"] = httpx.Response(200, headers=HTML, text=_html("Item hífen"))
    site.rotas[MIR + "/item_a"] = httpx.Response(200, headers=HTML, text=_html("Item sublinhado"))
    caps = {c.url: c for c in coletar(config_fontes, tmp_path, site.buscador(config_fontes))}
    hifen, sublinhado = caps[MIR + "/item-a"], caps[MIR + "/item_a"]
    assert hifen.arquivo != sublinhado.arquivo
    for c in (hifen, sublinhado):
        assert sha256_bytes((tmp_path / c.arquivo).read_bytes()) == c.sha256

    # arquivo adulterado: a extração recusa e a reexecução busca de novo
    (tmp_path / hifen.arquivo).write_text("adulterado", encoding="utf-8")
    rel = extrair_receita(tmp_path, config_fontes)
    assert any("hash do arquivo diverge" in f for f in rel.falhas)
    antes = len(site.chamadas)
    coletar(config_fontes, tmp_path, site.buscador(config_fontes))
    assert MIR + "/item-a" in site.urls[antes:]


def test_reexecucao_reusa_snapshot_sem_novas_requisicoes(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    primeira = coletar(config_fontes, tmp_path, site.buscador(config_fontes))
    antes = len(site.chamadas)
    segunda = coletar(config_fontes, tmp_path, site.buscador(config_fontes))
    novas = site.urls[antes:]
    # Só o que falhou (bloqueadas/redirecionamento externo) é tentado de novo.
    assert MIR not in novas
    assert PERGUNTAO_URL not in novas
    assert [c.sha256 for c in primeira] == [c.sha256 for c in segunda]


def test_coleta_parcial_nao_encolhe_o_snapshot(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    completa = coletar(config_fontes, tmp_path, site.buscador(config_fontes))
    validas = {c.url for c in completa if c.status == 200}
    coletar(
        config_fontes,
        tmp_path,
        site.buscador(config_fontes),
        max_paginas=1,
        incluir_perguntao=False,
        reusar=False,
    )
    depois = list(ler_jsonl(tmp_path / ARQUIVO_CAPTURAS, Captura))
    assert validas <= {c.url for c in depois}
    rel = extrair_receita(tmp_path, config_fontes)
    assert rel.perguntao is not None
    assert rel.perguntao.total == 5


def test_snapshot_grava_bruto_texto_limpo_e_registro(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    coletar(config_fontes, tmp_path, site.buscador(config_fontes), incluir_perguntao=False)
    caps = list(ler_jsonl(tmp_path / ARQUIVO_CAPTURAS, Captura))
    manual = next(c for c in caps if c.url == MIR)
    bruto = (tmp_path / manual.arquivo).read_bytes()
    assert manual.arquivo.startswith("paginas/manual-mir-")
    assert manual.sha256 == sha256_bytes(bruto)
    assert manual.tamanho == len(bruto)
    md = (tmp_path / manual.arquivo).with_suffix(".md").read_text(encoding="utf-8")
    assert md.startswith("# Manual")
    assert "Conteúdo de Manual." in md


def test_buscador_recusa_url_fora_da_politica(site: Site, config_fontes: ConfigFontes) -> None:
    b = site.buscador(config_fontes)
    for url in (
        "http://www.gov.br/receitafederal/x",
        "https://www.gov.br/economia/x",
        "https://exemplo.com/receitafederal/",
        "https://www.gov.br/receitafederal/pt-br/assuntos/noticias",
    ):
        with pytest.raises(ForaDaPoliticaError):
            b.buscar(url)
    assert site.chamadas == []


def _html_com_link(titulo: str, href: str, texto: str) -> str:
    return (
        f'<html><body><div id="content"><h1>{titulo}</h1><div id="content-core">'
        f'<p>Conteúdo de {titulo}.</p><p><a href="{href}">{texto}</a></p></div></div></body></html>'
    )


def test_links_de_pagina_duplicada_tambem_sao_seguidos(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    """Mesmo texto ("Detalhes"), destinos diferentes: a deduplicação é do texto, não dos links."""
    site.rotas[MIR] = httpx.Response(
        200, headers=HTML, text=_html_com_link("Igual", MIR + "/item-a", "Detalhes")
    )
    site.rotas[BASE + "limites"] = httpx.Response(
        200, headers=HTML, text=_html_com_link("Igual", MIR + "/item-b", "Detalhes")
    )
    site.rotas[MIR + "/item-a"] = httpx.Response(200, headers=HTML, text=_html("Item A"))
    site.rotas[MIR + "/item-b"] = httpx.Response(200, headers=HTML, text=_html("Item B"))
    caps = {c.url: c for c in coletar(config_fontes, tmp_path, site.buscador(config_fontes))}
    assert caps[BASE + "limites"].duplicata_de == MIR
    assert caps[MIR + "/item-a"].status == 200
    assert caps[MIR + "/item-b"].status == 200


def test_duplicata_volta_a_ser_unica_apos_coleta_parcial(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    site.rotas[MIR] = httpx.Response(200, headers=HTML, text=_html("Igual"))
    site.rotas[BASE + "limites"] = httpx.Response(200, headers=HTML, text=_html("Igual"))
    caps = {c.url: c for c in coletar(config_fontes, tmp_path, site.buscador(config_fontes))}
    assert caps[BASE + "limites"].duplicata_de == MIR

    site.rotas[MIR] = httpx.Response(200, headers=HTML, text=_html("Nova versão"))
    coletar(
        config_fontes,
        tmp_path,
        site.buscador(config_fontes),
        max_paginas=1,
        incluir_perguntao=False,
        reusar=False,
    )
    depois = {c.url: c for c in ler_jsonl(tmp_path / ARQUIVO_CAPTURAS, Captura)}
    assert depois[MIR].hash_conteudo != depois[BASE + "limites"].hash_conteudo
    assert depois[BASE + "limites"].duplicata_de is None

    rel = extrair_receita(tmp_path, config_fontes)
    assert rel.paginas_duplicadas == 0
    textos = [u.texto for u in ler_jsonl(tmp_path / "unidades.jsonl", Unidade)]
    assert any("Conteúdo de Igual." in t for t in textos)
    assert any("Conteúdo de Nova versão." in t for t in textos)


def test_extracao_nao_confia_em_duplicata_de_desatualizado(
    site: Site, config_fontes: ConfigFontes, tmp_path: Path
) -> None:
    """Manifesto antigo com duplicata_de apontando para conteúdo diferente: extrai mesmo assim."""
    coletar(config_fontes, tmp_path, site.buscador(config_fontes), incluir_perguntao=False)
    caps = list(ler_jsonl(tmp_path / ARQUIVO_CAPTURAS, Captura))
    for c in caps:
        if c.url == MIR + "/patrimonio":
            c.duplicata_de = MIR
    escrever_jsonl(tmp_path / ARQUIVO_CAPTURAS, caps)
    extrair_receita(tmp_path, config_fontes)
    ids = {u.id for u in ler_jsonl(tmp_path / "unidades.jsonl", Unidade)}
    assert any(i.startswith("rfb:preenchimento:manual-mir/patrimonio#") for i in ids)
