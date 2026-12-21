from pathlib import Path

from irpf_ai.pipelines.extracao.html import limpar_pagina, links_html, normalizar_url

FIXTURE = Path(__file__).parents[2] / "fixtures" / "receita" / "pagina_plone.html"
URL = "https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/preenchimento/manual-mir/patrimonio/patrimonio"


def _pagina():
    return limpar_pagina(FIXTURE.read_text(encoding="utf-8"), URL)


def test_extrai_titulo_descricao_e_remove_ruido() -> None:
    p = _pagina()
    md = p.markdown()
    assert p.titulo == "Patrimônio"
    assert p.descricao == "Como informar bens, direitos e dívidas."
    for ruido in (
        "Menu principal",
        "Compartilhe",
        "Rodapé",
        "Imprimir",
        "rastreio",
        "Você está aqui",
    ):
        assert ruido not in md


def test_secoes_preservam_hierarquia_e_ancoras() -> None:
    secoes = {s.ancora: s for s in _pagina().secoes}
    assert secoes["topo"].texto == "Texto introdutório da página de patrimônio."
    imoveis = secoes["bens-imoveis"]
    assert imoveis.hierarquia == ["Patrimônio", "Bens Imóveis"]
    assert "valor de aquisição" in imoveis.texto
    assert "- Escritura" in imoveis.texto
    assert "  - Matrícula atualizada" in imoveis.texto
    assert "iptu" in imoveis.ancoras  # âncora de item fica registrada, mas não vira a da seção
    construcao = secoes["imovel-em-construcao"]
    assert construcao.hierarquia == ["Patrimônio", "Bens Imóveis", "Imóvel em construção"]
    # id do próprio título tem prioridade; âncoras internas ficam registradas
    financeiros = secoes["financeiros"]
    assert "04 | Aplicações e investimentos" in financeiros.texto
    assert "exterior" in financeiros.ancoras
    # âncora vazia logo antes do título pertence ao título seguinte
    assert "saiba" in secoes
    assert secoes["saiba"].titulo == "Saiba Mais"


def test_secao_so_de_links_e_navegacao() -> None:
    secoes = {s.ancora: s for s in _pagina().secoes}
    assert secoes["saiba"].navegacao
    assert not secoes["bens-imoveis"].navegacao
    assert not secoes["financeiros"].navegacao  # texto com link dentro continua conteúdo


def test_ancoras_repetidas_ficam_unicas() -> None:
    ancoras = [s.ancora for s in _pagina().secoes]
    assert len(ancoras) == len(set(ancoras))
    assert "bens-imoveis-2" in ancoras


def test_markdown_tem_titulos_com_ancora() -> None:
    md = _pagina().markdown()
    assert "## Bens Imóveis {#bens-imoveis}" in md
    assert "### Imóvel em construção {#imovel-em-construcao}" in md
    assert "âncoras: #exterior" in md


def test_links_html_descarta_arquivos_resolveuid_e_fragmentos() -> None:
    links = links_html(FIXTURE.read_text(encoding="utf-8"), URL)
    base = "https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/preenchimento/manual-mir"
    assert f"{base}/patrimonio/bens-financeiros" in links
    assert f"{base}/glossario" in links
    assert not any("resolveuid" in u or u.endswith(".pdf") for u in links)
    assert "https://www.exemplo.com/fora" in links  # a política de domínio é do crawler
    assert not any("acesso-a-informacao" in u for u in links)  # rodapé fora do #content


def test_normalizar_url() -> None:
    assert normalizar_url("HTTPS://WWW.GOV.BR/a/b/?x=1#frag") == "https://www.gov.br/a/b"
