from __future__ import annotations

from pathlib import Path

from irpf_ai.pipelines.coleta.crawler import ARQUIVO_CAPTURAS, Captura
from irpf_ai.pipelines.comum import Unidade, agora, escrever_jsonl, ler_jsonl, sha256_bytes
from irpf_ai.pipelines.config import ConfigFontes
from irpf_ai.pipelines.extracao.receita import ARQUIVO_UNIDADES, extrair_receita
from tests.unit.pipelines.apoio import BASE, PERGUNTAO_URL, perguntao_sintetico

FIXTURE = Path(__file__).parents[2] / "fixtures" / "receita" / "pagina_plone.html"
URL = BASE + "manual-mir/patrimonio/patrimonio"


def _snapshot(tmp_path: Path) -> Path:
    html = FIXTURE.read_bytes()
    pdf = perguntao_sintetico()
    (tmp_path / "paginas").mkdir()
    (tmp_path / "perguntao").mkdir()
    (tmp_path / "paginas" / "patrimonio.html").write_bytes(html)
    (tmp_path / "perguntao" / "p.pdf").write_bytes(pdf)
    momento = agora()
    comum = {"capturado_em": momento, "content_type": "text/html"}
    escrever_jsonl(
        tmp_path / ARQUIVO_CAPTURAS,
        [
            Captura(
                url=URL,
                url_final=URL,
                status=200,
                sha256=sha256_bytes(html),
                arquivo="paginas/patrimonio.html",
                tipo="pagina",
                **comum,
            ),
            Captura(
                url=URL + "-copia",
                url_final=URL,
                status=200,
                sha256=sha256_bytes(html),
                arquivo="paginas/patrimonio.html",
                tipo="pagina",
                duplicata_de=URL,
                **comum,
            ),
            Captura(
                url=BASE + "regimes",
                url_final=BASE + "regimes",
                status=404,
                tipo="pagina",
                erro="HTTP 404",
                **comum,
            ),
            Captura(
                url=PERGUNTAO_URL,
                url_final=PERGUNTAO_URL,
                status=200,
                sha256=sha256_bytes(pdf),
                arquivo="perguntao/p.pdf",
                tipo="perguntao",
                **comum,
            ),
        ],
    )
    return tmp_path


def test_extracao_da_receita_gera_unidades_com_proveniencia(
    tmp_path: Path, config_fontes: ConfigFontes
) -> None:
    snap = _snapshot(tmp_path)
    rel = extrair_receita(snap, config_fontes)

    unidades = {u.id: u for u in ler_jsonl(snap / ARQUIVO_UNIDADES, Unidade)}
    assert rel.paginas == 1
    assert rel.paginas_duplicadas == 1
    assert rel.falhas == [f"{BASE}regimes: HTTP 404"]
    assert rel.perguntao is not None
    assert rel.perguntao.incluidas == 3
    assert rel.unidades == len(unidades) == rel.secoes + 3

    pid = "rfb:preenchimento:manual-mir/patrimonio/patrimonio"
    topo = unidades[f"{pid}#topo"]
    assert topo.texto.startswith("Como informar bens, direitos e dívidas.")
    assert topo.url == URL
    imoveis = unidades[f"{pid}#bens-imoveis"]
    # sem âncora real no HTML: id usa a chave interna, URL fica sem fragmento
    assert imoveis.url == URL
    assert imoveis.ancora is None
    financeiros = unidades[f"{pid}#financeiros"]
    assert financeiros.url == f"{URL}#financeiros"
    assert financeiros.ancora == "financeiros"
    assert imoveis.metodo == "html"
    assert imoveis.hash_origem == sha256_bytes(FIXTURE.read_bytes())
    assert imoveis.fonte_id == "rfb:manual-receita-federal"
    assert "rfb:perguntao-teste:q002" in unidades
    assert f"{pid}#saiba" not in unidades  # seção só de links não vira unidade


def test_reexecutar_extracao_e_deterministica(tmp_path: Path, config_fontes: ConfigFontes) -> None:
    snap = _snapshot(tmp_path)
    extrair_receita(snap, config_fontes)
    primeira = (snap / ARQUIVO_UNIDADES).read_bytes()
    extrair_receita(snap, config_fontes)
    assert (snap / ARQUIVO_UNIDADES).read_bytes() == primeira
