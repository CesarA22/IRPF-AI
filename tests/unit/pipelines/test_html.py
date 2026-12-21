from pathlib import Path

from irpf_ai.pipelines.extracao.html import (
    PaginaLimpa,
    Secao,
    limpar_pagina,
    links_html,
    normalizar_url,
)

FIXTURE = Path(__file__).parents[2] / "fixtures" / "receita" / "pagina_plone.html"
URL = "https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/preenchimento/manual-mir/patrimonio/patrimonio"

# Casos de borda dos itens 5 e 6 do review do #23 (sintético).
HTML_BORDAS = """
<div id="content"><h1>Bordas</h1><div id="content-core">
  <h2>Resumo</h2><p>Primeiro.</p>
  <h2 id="resumo">Outro título</h2><p>Segundo.</p>
  <p><a name="solta"></a></p><h2 id="propria">Com duas âncoras</h2><p>Terceiro.</p>
  <h2>Links soltos</h2><a href="/x">Link X</a> | <a href="/y">Link Y</a>
  <h2>Âncora com texto</h2><p><a name="nota">Texto dentro de âncora sem href.</a></p>
  <h2>Misto</h2><p>Veja <a href="/z">este link</a> para detalhes.</p>
  <h2>Com comentário</h2><!-- comentário escondido --><p><a href="/w">Só um link</a></p>
</div></div>
"""


def _pagina() -> PaginaLimpa:
    return limpar_pagina(FIXTURE.read_text(encoding="utf-8"), URL)


def _por_titulo(p: PaginaLimpa) -> dict[str, Secao]:
    return {s.titulo: s for s in p.secoes}


def test_extrai_titulo_descricao_e_remove_ruido() -> None:
    p = _pagina()
    md = p.markdown()
    assert p.titulo == "Patrimônio"
    assert p.descricao == "Como informar bens, direitos e dívidas."
    for ruido in ("Menu principal", "Compartilhe", "Rodapé", "Imprimir", "rastreio", "Você está"):
        assert ruido not in md


def test_secoes_preservam_hierarquia_e_ancoras_reais() -> None:
    secoes = {s.chave: s for s in _pagina().secoes}
    assert secoes["topo"].texto == "Texto introdutório da página de patrimônio."
    assert secoes["topo"].ancora is None
    imoveis = secoes["bens-imoveis"]
    assert imoveis.hierarquia == ["Patrimônio", "Bens Imóveis"]
    assert "valor de aquisição" in imoveis.texto
    assert "- Escritura" in imoveis.texto
    assert "  - Matrícula atualizada" in imoveis.texto
    # sem âncora real no título: chave é slug, mas não há fragmento citável
    assert imoveis.ancora is None
    assert "iptu" in imoveis.ancoras  # âncora de item fica registrada, mas não vira a da seção
    construcao = secoes["imovel-em-construcao"]
    assert construcao.hierarquia == ["Patrimônio", "Bens Imóveis", "Imóvel em construção"]
    assert construcao.ancora is None
    financeiros = secoes["financeiros"]
    assert financeiros.ancora == "financeiros"
    assert "04 | Aplicações e investimentos" in financeiros.texto
    assert "exterior" in financeiros.ancoras
    # âncora vazia logo antes do título pertence ao título seguinte
    assert secoes["saiba"].titulo == "Saiba Mais"
    assert secoes["saiba"].ancora == "saiba"


def test_chaves_unicas_e_slug_nao_toma_id_real() -> None:
    chaves = [s.chave for s in _pagina().secoes]
    assert len(chaves) == len(set(chaves))
    assert "bens-imoveis-2" in chaves
    bordas = _por_titulo(limpar_pagina(HTML_BORDAS, URL))
    resumo, outro = bordas["Resumo"], bordas["Outro título"]
    assert (outro.ancora, outro.chave) == ("resumo", "resumo")
    assert (resumo.ancora, resumo.chave) == (None, "resumo-2")


def test_id_do_titulo_tem_prioridade_sobre_ancora_anterior() -> None:
    secao = _por_titulo(limpar_pagina(HTML_BORDAS, URL))["Com duas âncoras"]
    assert secao.ancora == "propria"
    assert secao.ancoras == ["propria", "solta"]


def test_classificacao_de_links_e_comentarios() -> None:
    p = limpar_pagina(HTML_BORDAS, URL)
    secoes = _por_titulo(p)
    assert secoes["Links soltos"].navegacao
    assert secoes["Com comentário"].navegacao
    ancora_texto = secoes["Âncora com texto"]
    assert not ancora_texto.navegacao
    assert ancora_texto.texto == "Texto dentro de âncora sem href."
    assert not secoes["Misto"].navegacao
    assert "comentário escondido" not in p.markdown()
    fixture = {s.chave: s for s in _pagina().secoes}
    assert fixture["saiba"].navegacao
    assert not fixture["financeiros"].navegacao  # texto com link dentro continua conteúdo


def test_markdown_so_mostra_ancora_real() -> None:
    md = _pagina().markdown()
    assert "## Bens Imóveis\n" in md
    assert "### Imóvel em construção\n" in md
    assert "## Bens Financeiros {#financeiros}" in md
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
