from __future__ import annotations

from irpf_ai.pipelines.comum import Unidade, agora
from irpf_ai.pipelines.config import ConfigFontes, carregar_config
from irpf_ai.pipelines.extracao.perguntao import (
    RelatorioPerguntao,
    _Linha,
    _parse,
    extrair_perguntas,
    refluir,
)
from irpf_ai.pipelines.normativo import grafo
from tests.unit.pipelines.apoio import Linha, pdf_de_paginas, perguntao_sintetico


def _extrair(
    cfg: ConfigFontes, pdf: bytes | None = None
) -> tuple[list[Unidade], RelatorioPerguntao]:
    return extrair_perguntas(
        pdf or perguntao_sintetico(),
        cfg.perguntao,
        url=cfg.perguntao.url,
        capturado_em=agora(),
        hash_origem="h",
    )


def _bens(*linhas: Linha) -> bytes:
    return pdf_de_paginas([[("DECLARAÇÃO DE BENS E DIREITOS", "b", 14), *linhas]])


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


def test_numero_em_texto_normal_fica_na_resposta(config_fontes: ConfigFontes) -> None:
    q3 = _extrair(config_fontes)[0][1]
    assert q3.hierarquia == ["DECLARAÇÃO DE BENS E DIREITOS", "IMÓVEIS"]
    assert "999 — número fora de sequência fica na resposta." in q3.texto


def test_lacuna_no_meio_nao_engole_as_seguintes(config_fontes: ConfigFontes) -> None:
    pdf = _bens(
        ("001 — Primeira?", "b", 10),
        ("Resposta um.", "r", 10),
        ("003 — Terceira?", "b", 10),
        ("Resposta três.", "r", 10),
        ("004 — Quarta?", "b", 10),
        ("Resposta quatro.", "r", 10),
    )
    unidades, rel = _extrair(config_fontes, pdf)
    assert [u.numero for u in unidades] == [1, 3, 4]
    assert rel.numeros_faltantes == [2]
    assert unidades[0].texto.splitlines() == ["001 — Primeira?", "Resposta um."]


def test_inicio_ausente_e_registrado(config_fontes: ConfigFontes) -> None:
    pdf = _bens(("002 — Segunda?", "b", 10), ("Resposta.", "r", 10))
    unidades, rel = _extrair(config_fontes, pdf)
    assert [u.numero for u in unidades] == [2]
    assert rel.numeros_faltantes == [1]


def test_salto_grande_e_recusado_e_vira_texto(config_fontes: ConfigFontes) -> None:
    pdf = _bens(
        ("001 — Primeira?", "b", 10),
        ("Resposta com destaque:", "r", 10),
        ("500 — LINHA EM NEGRITO NUMERADA", "b", 10),
        ("002 — Segunda?", "b", 10),
        ("Resposta.", "r", 10),
    )
    unidades, rel = _extrair(config_fontes, pdf)
    assert [u.numero for u in unidades] == [1, 2]
    assert "500 — LINHA EM NEGRITO NUMERADA" in unidades[0].texto
    assert rel.candidatos_recusados == ["500 (pág. 1, após 001)"]


def test_reconhece_travessao_en_dash_e_subtopico() -> None:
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


def test_salto_seguido_de_sequencia_consistente_e_recuperado(
    config_fontes: ConfigFontes,
) -> None:
    """Lacuna maior que qualquer janela: 012 e 013 não podem cair dentro da 001."""
    pdf = pdf_de_paginas(
        [
            [
                ("DECLARAÇÃO DE BENS E DIREITOS", "b", 14),
                ("001 — Primeira?", "b", 10),
                ("Resposta um.", "r", 10),
            ],
            [
                ("012 — Décima segunda?", "b", 10),
                ("Resposta doze.", "r", 10),
                ("013 — Décima terceira?", "b", 10),
                ("Resposta treze.", "r", 10),
            ],
        ]
    )
    unidades, rel = _extrair(config_fontes, pdf)
    assert [(u.numero, u.pagina) for u in unidades] == [(1, 1), (12, 2), (13, 2)]
    assert unidades[0].texto.splitlines() == ["001 — Primeira?", "Resposta um."]
    assert unidades[1].url == config_fontes.perguntao.url + "#page=2"
    assert unidades[2].texto.splitlines() == ["013 — Décima terceira?", "Resposta treze."]
    assert rel.numeros_faltantes == list(range(2, 12))
    assert rel.candidatos_recusados == []


def test_candidato_isolado_entre_sequencias_e_recusado(config_fontes: ConfigFontes) -> None:
    pdf = _bens(
        ("001 — Primeira?", "b", 10),
        ("Resposta.", "r", 10),
        ("040 — DESTAQUE NUMERADO", "b", 10),
        ("002 — Segunda?", "b", 10),
        ("Resposta.", "r", 10),
        ("003 — Terceira?", "b", 10),
        ("Resposta.", "r", 10),
    )
    unidades, rel = _extrair(config_fontes, pdf)
    assert [u.numero for u in unidades] == [1, 2, 3]
    assert "040 — DESTAQUE NUMERADO" in unidades[0].texto
    assert rel.candidatos_recusados == ["040 (pág. 1, após 001)"]


def test_o_perguntao_inteiro_entra_na_carga() -> None:
    # #263: prazo, obrigatoriedade, retificação e os outros que ficaram fora do #8
    cfg = carregar_config().perguntao
    assert len(cfg.capitulos) == 49
    assert cfg.capitulos_excluidos == []
    # valem para a declaração inteira: a ligação a uma seção seria inventada
    da_declaracao = ("PRAZO PARA APRESENTACAO", "RESTITUICAO / COMPENSACAO DO IR")
    assert [cfg.capitulos[c] for c in da_declaracao] == [[], []]
    assert cfg.capitulos["ATIVIDADE RURAL - DESPESAS"] == [14]


def test_capitulo_sem_secao_entra_sem_ligacao_a_uma(config_fontes: ConfigFontes) -> None:
    config_fontes.perguntao.capitulos["PRAZO PARA APRESENTACAO"] = []
    unidades, rel = _extrair(config_fontes)
    assert [u.numero for u in unidades if not u.secoes_sugeridas] == [1]
    assert rel.incluidas == 4
    _, rels = grafo(unidades)
    assert {r.de[1] for r in rels if r.tipo == "TRATA_DE"} == {u.id for u in unidades[1:]}
