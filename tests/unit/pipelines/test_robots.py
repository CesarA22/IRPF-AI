from irpf_ai.pipelines.coleta.robots import Robots

UA = "irpf-ai-poc-coleta/0.1"

ROBOTS_GOVBR = """
Sitemap: https://www.gov.br/sitemap.xml.gz
User-agent: Yandex
Disallow: /mre

User-Agent: *
Disallow: /economia/pt-br/internet/*
Disallow: /*sendto_form$
Disallow: /ebserh/*?
Allow: /privado/publico
Disallow: /privado
"""


def test_grupo_curinga_e_padroes_com_asterisco_e_ancora() -> None:
    r = Robots.interpretar(ROBOTS_GOVBR, UA)
    assert r.permite("https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda")
    assert r.permite("https://www.gov.br/mre/pt-br")  # regra só do Yandex
    assert not r.permite("https://www.gov.br/economia/pt-br/internet/x")
    assert not r.permite("https://www.gov.br/receitafederal/doc/sendto_form")
    assert r.permite("https://www.gov.br/receitafederal/doc/sendto_form/mais")  # $ ancora no fim
    assert not r.permite("https://www.gov.br/ebserh/pagina?x=1")
    assert r.permite("https://www.gov.br/ebserh/pagina")


def test_regra_mais_longa_vence_e_empate_favorece_allow() -> None:
    r = Robots.interpretar(ROBOTS_GOVBR, UA)
    assert r.permite("https://www.gov.br/privado/publico/x")
    assert not r.permite("https://www.gov.br/privado/outro")
    empate = Robots.interpretar("User-agent: *\nDisallow: /a\nAllow: /a\n", UA)
    assert empate.permite("https://www.gov.br/a")


def test_grupo_especifico_tem_precedencia_e_crawl_delay() -> None:
    texto = "User-agent: *\nDisallow: /\n\nUser-agent: irpf-ai-poc-coleta\nCrawl-delay: 3\nDisallow: /bloqueado\n"
    r = Robots.interpretar(texto, UA)
    assert r.permite("https://www.gov.br/receitafederal")
    assert not r.permite("https://www.gov.br/bloqueado/x")
    assert r.crawl_delay == 3.0


def test_disallow_vazio_libera_tudo() -> None:
    assert Robots.interpretar("User-agent: *\nDisallow:\n", UA).permite("https://www.gov.br/x")
