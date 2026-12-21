from __future__ import annotations

from irpf_ai.pipelines.comum import agora
from irpf_ai.pipelines.config import ConfigFontes
from irpf_ai.pipelines.extracao.perguntao import _Linha, _parse, extrair_perguntas, refluir
from tests.unit.pipelines.apoio import perguntao_sintetico


def _extrair(cfg: ConfigFontes):
    return extrair_perguntas(
        perguntao_sintetico(),
        cfg.perguntao,
        url=cfg.perguntao.url,
        capturado_em=agora(),
        hash_origem="h",
    )


def test_numera_todas_e_filtra_por_capitulo(config_fontes: ConfigFontes) -> None:
    unidades, rel = _extrair(config_fontes)
    assert rel.total == 5
    assert rel.numeros_faltantes == []
    assert [u.numero for u in unidades] == [2, 3, 4]
    assert rel.incluidas == 3
    assert rel.capitulos_desconhecidos == ["CAPITULO NOVO"]
    assert rel.por_capitulo["PRAZO PARA APRESENTACAO"] == 1  # título em duas linhas


def test_pergunta_tem_proveniencia_e_texto_limpo(config_fontes: ConfigFontes) -> None:
    q2 = _extrair(config_fontes)[0][0]
    assert q2.id == "rfb:perguntao-teste:q002"
    assert q2.fonte_id == "rfb:manual-receita-federal"
    assert q2.tipo == "pergunta"
    assert q2.titulo == "Como declarar imóvel?"
    assert q2.hierarquia == ["DECLARAÇÃO DE BENS E DIREITOS", "IMÓVEIS"]
    assert q2.secoes_sugeridas == [11, 12]
    assert q2.pagina == 2
    assert q2.url == config_fontes.perguntao.url + "#page=2"
    assert q2.ano_calendario == 2025
    assert q2.texto.splitlines() == [
        "002 — Como declarar imóvel?",
        "Pelo custo de aquisição, sem atualização.",
        "- Item com marcador.",
        "Consulte a pergunta 001",
    ]
    assert "Retorno" not in q2.texto


def test_numero_fora_de_sequencia_fica_na_resposta(config_fontes: ConfigFontes) -> None:
    q3 = _extrair(config_fontes)[0][1]
    assert q3.hierarquia == ["DECLARAÇÃO DE BENS E DIREITOS", "IMÓVEIS"]
    assert "999 - número fora de sequência fica na resposta." in q3.texto


def test_reconhece_travessao_do_pdf_real_e_subtopico() -> None:
    linhas = [
        _Linha("GANHO DE CAPITAL", True, 14.0, 1),
        _Linha("ALIENAÇÃO DE IMÓVEL", True, 10.0, 1),
        _Linha("001 — Como apurar?", True, 10.0, 1),
        _Linha("Pelo GCAP.", False, 10.0, 1),
        _Linha("NOTA EM DESTAQUE", True, 10.0, 1),
        _Linha("que continua a resposta.", False, 10.0, 1),
        _Linha("PERMUTA", True, 10.0, 2),
        _Linha("002 \u2013 Permuta sem torna?", True, 10.0, 2),
        _Linha("Não há ganho.", False, 10.0, 2),
    ]
    p1, p2 = _parse(linhas)
    assert (p1.numero, p1.capitulo, p1.subtopico) == (1, "GANHO DE CAPITAL", "ALIENAÇÃO DE IMÓVEL")
    assert p1.enunciado == ["Como apurar?"]
    assert p1.resposta == ["Pelo GCAP.", "NOTA EM DESTAQUE", "que continua a resposta."]
    assert (p2.numero, p2.subtopico, p2.pagina) == (2, "PERMUTA", 2)


def test_refluir_junta_linhas_quebradas_e_preserva_itens() -> None:
    linhas = [
        "Texto quebrado",
        "no meio da frase.",
        "1 - primeiro item",
        "a) alínea",
        "continuada;",
        "Nova frase.",
    ]
    assert refluir(linhas).splitlines() == [
        "Texto quebrado no meio da frase.",
        "1 - primeiro item",
        "a) alínea continuada;",
        "Nova frase.",
    ]
