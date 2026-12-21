from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import httpx
import pytest

from irpf_ai.pipelines.coleta.crawler import (
    ARQUIVO_CAPTURAS,
    BuscadorEducado,
    Captura,
    ForaDaPoliticaError,
    Relogio,
    coletar,
)
from irpf_ai.pipelines.comum import ler_jsonl, sha256_bytes
from irpf_ai.pipelines.config import ConfigFontes
from tests.unit.pipelines.apoio import BASE, PERGUNTAO_URL

MIR = BASE + "manual-mir"
PDF = b"%PDF-1.7 sintetico"


def _html(titulo: str, *links: str) -> str:
    anchors = "".join(f'<a href="{u}">{u}</a>' for u in links)
    return (
        f'<html><body><div id="content"><h1>{titulo}</h1><div id="content-core">'
        f"<p>Conteúdo de {titulo}.</p><p>{anchors}</p></div></div></body></html>"
    )


PAGINAS = {
    MIR: _html(
        "Manual",
        MIR + "/patrimonio",
        MIR + "/glossario",
        MIR + "/bloqueada",
        MIR + "/redireciona",
        BASE + "regimes",  # fora de prefixos_seguir
        "https://www.exemplo.com/receitafederal/x",
    ),
    MIR + "/patrimonio": _html("Patrimônio", MIR + "/patrimonio/bens"),
    MIR + "/patrimonio/bens": _html("Bens", MIR + "/patrimonio/bens/neto"),
    MIR + "/patrimonio/bens/neto": _html("Neto"),
    BASE + "limites": _html("Glossário"),
    # HTML diferente (bytes), mesmo conteúdo de limites: é duplicata
    MIR + "/glossario": _html("Glossário").replace("<body>", "<body><!-- versão 2 -->"),
}


class FakeRelogio(Relogio):
    def __init__(self) -> None:
        self.t = 100.0
        self.dormidas: list[float] = []
        super().__init__(agora=lambda: self.t, dormir=self._dormir)

    def _dormir(self, s: float) -> None:
        self.dormidas.append(s)
        self.t += s


@pytest.fixture
def site() -> tuple[httpx.MockTransport, list[tuple[float, str]], FakeRelogio]:
    relogio = FakeRelogio()
    chamadas: list[tuple[float, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        chamadas.append((relogio.t, url))
        assert req.headers["user-agent"] == "irpf-ai-poc-coleta/0.1"
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow: /*/manual-mir/bloqueada$\n")
        if url == MIR + "/redireciona":
            return httpx.Response(302, headers={"location": "https://www.exemplo.com/fora"})
        if url == PERGUNTAO_URL:
            return httpx.Response(200, content=PDF, headers={"content-type": "application/pdf"})
        if url in PAGINAS:
            return httpx.Response(
                200, text=PAGINAS[url], headers={"content-type": "text/html; charset=utf-8"}
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler), chamadas, relogio


def _buscador(
    transport: httpx.MockTransport, cfg: ConfigFontes, relogio: Relogio
) -> BuscadorEducado:
    cliente = httpx.Client(transport=transport, headers={"User-Agent": cfg.coleta.user_agent})
    return BuscadorEducado(cliente=cliente, cfg=cfg.coleta, relogio=relogio)


def test_coleta_respeita_allowlist_robots_profundidade_e_intervalo(
    site, config_fontes, tmp_path: Path
) -> None:
    transport, chamadas, relogio = site
    caps = coletar(config_fontes, tmp_path, _buscador(transport, config_fontes, relogio))

    urls = [u for _, u in chamadas]
    assert urls[0] == "https://www.gov.br/robots.txt"
    assert urls.count("https://www.gov.br/robots.txt") == 1
    assert MIR + "/bloqueada" not in urls  # robots.txt
    assert not any("exemplo.com" in u for u in urls)  # domínio e redirecionamento externos
    assert BASE + "regimes" not in urls  # fora dos prefixos a seguir
    assert MIR + "/patrimonio/bens" in urls  # profundidade 2
    assert MIR + "/patrimonio/bens/neto" not in urls  # profundidade 3 > 2
    assert PERGUNTAO_URL in urls

    tempos = [t for t, _ in chamadas]
    assert all(b - a >= 1.5 for a, b in pairwise(tempos))

    por_url = {c.url: c for c in caps}
    assert por_url[MIR + "/bloqueada"].status == 0
    assert "robots" in (por_url[MIR + "/bloqueada"].erro or "")
    assert "allowlist" in (por_url[MIR + "/redireciona"].erro or "")
    assert por_url[MIR + "/glossario"].duplicata_de == BASE + "limites"
    assert por_url[MIR + "/patrimonio"].duplicata_de is None
    perg = por_url[PERGUNTAO_URL]
    assert perg.sha256 == sha256_bytes(PDF)
    assert (tmp_path / perg.arquivo).read_bytes() == PDF


def test_snapshot_grava_bruto_texto_limpo_e_registro(site, config_fontes, tmp_path: Path) -> None:
    transport, _, relogio = site
    coletar(
        config_fontes,
        tmp_path,
        _buscador(transport, config_fontes, relogio),
        incluir_perguntao=False,
    )

    caps = list(ler_jsonl(tmp_path / ARQUIVO_CAPTURAS, Captura))
    manual = next(c for c in caps if c.url == MIR)
    bruto = (tmp_path / manual.arquivo).read_bytes()
    assert manual.arquivo == "paginas/manual-mir.html"
    assert manual.sha256 == sha256_bytes(bruto)
    assert manual.tamanho == len(bruto)
    md = (tmp_path / "paginas" / "manual-mir.md").read_text(encoding="utf-8")
    assert md.startswith("# Manual")
    assert "Conteúdo de Manual." in md


def test_reexecucao_reusa_snapshot_sem_novas_requisicoes(
    site, config_fontes, tmp_path: Path
) -> None:
    transport, chamadas, relogio = site
    primeira = coletar(config_fontes, tmp_path, _buscador(transport, config_fontes, relogio))
    antes = len(chamadas)
    segunda = coletar(config_fontes, tmp_path, _buscador(transport, config_fontes, relogio))
    novas = [u for _, u in chamadas[antes:]]
    # Só o que falhou (bloqueadas/redirecionamento externo) é tentado de novo.
    assert MIR not in novas
    assert PERGUNTAO_URL not in novas
    assert [c.sha256 for c in primeira] == [c.sha256 for c in segunda]


def test_buscador_recusa_url_fora_da_politica(site, config_fontes) -> None:
    transport, chamadas, relogio = site
    b = _buscador(transport, config_fontes, relogio)
    for url in (
        "http://www.gov.br/receitafederal/x",
        "https://www.gov.br/economia/x",
        "https://exemplo.com/receitafederal/",
    ):
        with pytest.raises(ForaDaPoliticaError):
            b.buscar(url)
    assert chamadas == []
