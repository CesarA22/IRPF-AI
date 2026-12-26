from __future__ import annotations

import pytest

from irpf_ai.pipelines.extracao.legislacao import (
    CitacaoAbertaError,
    ColisaoDeRedacaoError,
    dispositivos,
    romano,
)

URN = "urn:lex:br:federal:lei:1995-12-26;9250"
ROTULO = "Lei nº 9.250/1995"

# HTML SINTÉTICO no formato do texto compilado do planalto (windows-1252, <p>, <strike>).
HTML = """<html><head><meta http-equiv="Content-Type" content="text/html; charset=windows-1252"></head>
<body>
<p>LEI Nº 9.250, DE 26 DE DEZEMBRO DE 1995.</p>
<p>Altera a legislação do imposto de renda das pessoas físicas e dá outras providências.</p>
<p>CAPÍTULO I</p>
<p>Art. 1º Texto do artigo primeiro.</p>
<p>Art. 2º Texto do caput do artigo segundo:</p>
<p>I - primeiro inciso;</p>
<p>II - segundo inciso, com alíneas:</p>
<p>a) alínea a;</p>
<p>b) alínea b.</p>
<p>§ 1º Parágrafo primeiro do artigo segundo.</p>
<p>§ 2º Parágrafo segundo, com incisos:</p>
<p>I - inciso do parágrafo.</p>
<p><strike>§ 3º Redação antiga do parágrafo terceiro.</strike></p>
<p>§ 3º Redação nova do parágrafo terceiro. <a href="x">(Redação dada pela Lei nº 15.270, de 2025)</a></p>
<p><strike>§ 4º Parágrafo que deixou de existir.</strike> <a href="x">(Revogado pela Lei nº 14.754, de 2023)</a></p>
<p>Art. 6º-A Artigo incluído com letra. <a href="x">(Incluído pela Lei nº 15.270, de 2025)</a></p>
<p>Parágrafo único. Parágrafo único do artigo 6º-A.</p>
<p>Brasília, 26 de dezembro de 1995.</p>
</body></html>""".encode("cp1252")


def _por_urn() -> dict[str, object]:
    return {d.urn: d for d in dispositivos(HTML, URN, ROTULO)}


def test_romanos() -> None:
    assert [romano(x) for x in ("I", "IV", "IX", "XIV", "XL", "XCIX")] == [1, 4, 9, 14, 40, 99]


def test_hierarquia_e_urn_lexml() -> None:
    d = _por_urn()
    esperadas = {
        f"{URN}!art1_cpt",
        f"{URN}!art2_cpt",
        f"{URN}!art2_cpt_inc1",
        f"{URN}!art2_cpt_inc2",
        f"{URN}!art2_cpt_inc2_ali1",
        f"{URN}!art2_cpt_inc2_ali2",
        f"{URN}!art2_par1",
        f"{URN}!art2_par2",
        f"{URN}!art2_par2_inc1",
        f"{URN}!art2_par3",
        f"{URN}!art2_par3@redacao1",
        f"{URN}!art2_par4",
        f"{URN}!art6-A_cpt",
        f"{URN}!art6-A_par1u",
    }
    assert set(d) == esperadas
    ali = d[f"{URN}!art2_cpt_inc2_ali1"]
    assert ali.referencia == "Lei nº 9.250/1995, art. 2º, II, a"  # type: ignore[attr-defined]


def test_redacao_anterior_revogado_e_vigencia() -> None:
    d = _por_urn()
    atual = d[f"{URN}!art2_par3"]
    anterior = d[f"{URN}!art2_par3@redacao1"]
    revogado = d[f"{URN}!art2_par4"]
    incluido = d[f"{URN}!art6-A_cpt"]
    assert (atual.situacao, atual.ano_inicio, atual.ano_fim) == ("vigente", 2026, None)  # type: ignore[attr-defined]
    assert (anterior.situacao, anterior.ano_fim) == ("redacao_anterior", 2025)  # type: ignore[attr-defined]
    assert "Redação antiga" in anterior.texto  # type: ignore[attr-defined]
    assert (revogado.situacao, revogado.ano_fim) == ("revogado", 2023)  # type: ignore[attr-defined]
    assert (incluido.situacao, incluido.ano_inicio) == ("vigente", 2026)  # type: ignore[attr-defined]
    assert [a.lei_numero for a in incluido.anotacoes] == ["15270"]  # type: ignore[attr-defined]
    assert d[f"{URN}!art1_cpt"].ano_inicio is None  # type: ignore[attr-defined]


def test_titulos_ementa_e_assinatura_ficam_de_fora() -> None:
    textos = " ".join(d.texto for d in dispositivos(HTML, URN, ROTULO))
    for fora in ("CAPÍTULO I", "Altera a legislação", "Brasília, 26 de dezembro"):
        assert fora not in textos


# ---------------------------------------------- review 6451035011 do #77 (Coruja)


def _html(*paragrafos: str, titulo: str = "LEI Nº 9.250, DE 26 DE DEZEMBRO DE 1995") -> bytes:
    corpo = "".join(f"<p>{p}</p>" for p in (titulo, *paragrafos))
    return f'<html><head><meta charset="utf-8"></head><body>{corpo}</body></html>'.encode()


def _urns(html: bytes) -> dict[str, object]:
    return {d.urn: d for d in dispositivos(html, URN, ROTULO)}


def test_ordinal_em_tag_e_sufixo_versus_separador() -> None:
    d = _urns(
        _html(
            "Art. 6<sup>o</sup> Texto base.",
            "Art. 6<sup>o</sup>-A. Texto novo.",
            "Art. 1º - O titular declara.",
        )
    )
    assert {f"{URN}!art6_cpt", f"{URN}!art6-A_cpt", f"{URN}!art1_cpt"} <= set(d)
    assert "Texto base" in d[f"{URN}!art6_cpt"].texto  # type: ignore[attr-defined]
    assert "Texto novo" in d[f"{URN}!art6-A_cpt"].texto  # type: ignore[attr-defined]
    assert not any("art1-O" in u for u in d)


def test_artigo_sem_o_ponto_depois_de_art_abre_o_proprio_contexto() -> None:
    """Na Lei nº 7.713, "Art 31." e "Art 40." não têm o ponto: o caput se perdia, e os incisos e
    parágrafos saíam como dos arts. 30 e 39 (#220)."""
    html = _html(
        "Arts. 28 e 29 (Revogados pela Lei nº 8.134, de 1990)",
        "Art. 30. Permanecem em vigor as isenções.",
        "Art 31. Ficam sujeitos à incidência do imposto de renda na fonte:",
        "I - as importâncias pagas ou creditadas a pessoas físicas;",
        "II - os valores resgatados dos Planos de Poupança e Investimento.",
        "§ 1º O imposto será retido por ocasião do pagamento ou crédito.",
        "§ 2º (Vetado).",
        "Art. 39. O disposto no art. 36 desta Lei não se aplicará às sociedades civis.",
        "Art 40. Fica sujeita ao pagamento do imposto de renda a pessoa física.",
        "§ 1º Considera-se ganho líquido o resultado positivo.",
        "§ 2º O ganho líquido será constituído:",
        "§ 3º Se o contribuinte apurar resultado negativo.",
        "§ 4º O imposto deverá ser pago.",
        "§ 5º (Revogado pela Lei nº 8.014, de 1990)",
        "§ 6º O Poder Executivo poderá baixar normas.",
        "Art. 41. As deduções de despesas.",
    )
    lidos = [(d.urn.split("!")[1], d.referencia) for d in dispositivos(html, URN, "Lei 7.713")]
    assert lidos == [
        ("art30_cpt", "Lei 7.713, art. 30"),
        ("art31_cpt", "Lei 7.713, art. 31"),
        ("art31_cpt_inc1", "Lei 7.713, art. 31, I"),
        ("art31_cpt_inc2", "Lei 7.713, art. 31, II"),
        ("art31_par1", "Lei 7.713, art. 31, § 1º"),
        ("art31_par2", "Lei 7.713, art. 31, § 2º"),
        ("art39_cpt", "Lei 7.713, art. 39"),
        ("art40_cpt", "Lei 7.713, art. 40"),
        *((f"art40_par{n}", f"Lei 7.713, art. 40, § {n}º") for n in range(1, 7)),
        ("art41_cpt", "Lei 7.713, art. 41"),
    ]


def test_artigo_sem_o_ponto_com_ordinal_em_tag_sufixo_e_redacao_riscada() -> None:
    d = _urns(
        _html(
            "Art. 9º Texto do artigo nono.",
            "<strike>Art 10. Redação de 2007.</strike> (Redação dada pela Lei nº 11.482, de 2007)",
            "Art 10. Redação de 2015. (Redação dada pela Lei nº 13.149, de 2015)",
            "Art 11<sup>o</sup> -A. Artigo com letra.",
            "Art 12. ..........................",
        )
    )
    assert set(d) == {
        f"{URN}!{x}" for x in ("art9_cpt", "art10_cpt", "art10_cpt@redacao1", "art11-A_cpt")
    }
    assert "Redação de 2015" in d[f"{URN}!art10_cpt"].texto  # type: ignore[attr-defined]
    assert d[f"{URN}!art10_cpt@redacao1"].ano_fim == 2015  # type: ignore[attr-defined]


def test_duas_redacoes_vigentes_do_mesmo_rotulo_abortam() -> None:
    import pytest

    from irpf_ai.pipelines.extracao.legislacao import ColisaoDeRedacaoError

    with pytest.raises(ColisaoDeRedacaoError, match="art3_cpt"):
        dispositivos(_html("Art. 3º Uma redação.", "Art. 3º Outra redação."), URN, ROTULO)


def test_revogacao_reconhecida_sem_depender_de_numero_e_ano() -> None:
    d = _urns(
        _html(
            "Art. 8 (Revogado pela Lei n<sup>o</sup> 14.754, de 2023)",
            "Art. 9º Texto.",
            "§ 1º (Revogado)",
        )
    )
    art8 = d[f"{URN}!art8_cpt"]
    par = d[f"{URN}!art9_par1"]
    assert (art8.situacao, art8.ano_fim) == ("revogado", 2023)  # type: ignore[attr-defined]
    assert par.situacao == "revogado"  # type: ignore[attr-defined]
    assert par.ano_fim is None  # type: ignore[attr-defined]  # a carga aplica a regra conservadora


def test_linha_do_tempo_de_tres_redacoes() -> None:
    d = _urns(
        _html(
            "<strike>Art. 5º Redação A.</strike>",
            "<strike>Art. 5º Redação B.</strike> (Redação dada pela Lei nº 14.754, de 2023)",
            "Art. 5º Redação C. (Redação dada pela Lei nº 15.270, de 2025)",
        )
    )
    a, b, c = d[f"{URN}!art5_cpt@redacao1"], d[f"{URN}!art5_cpt@redacao2"], d[f"{URN}!art5_cpt"]
    assert (a.ano_inicio, a.ano_fim) == (None, 2023)  # type: ignore[attr-defined]
    assert (b.ano_inicio, b.ano_fim) == (2024, 2025)  # type: ignore[attr-defined]
    assert (c.ano_inicio, c.ano_fim, c.situacao) == (2026, None, "vigente")  # type: ignore[attr-defined]


def test_titulo_com_ordinal_em_tag() -> None:
    from irpf_ai.pipelines.legislacao import identificar

    urn, _, data = identificar(
        _html("Art. 1º Texto.", titulo="LEI N<sup>o</sup> 9.250, DE 26 DE DEZEMBRO DE 1995"), "9250"
    )
    assert (urn, data) == (URN, "1995-12-26")


# ---------------------------------------------- review 6451143503 do #77 (Coruja)


def test_normalizacao_so_mexe_em_ordinal_de_rotulo_e_de_numero_de_lei() -> None:
    from irpf_ai.pipelines.extracao.legislacao import normalizar

    assert normalizar("Art. 3º Em 2025 o limite é maior.") == "Art. 3º Em 2025 o limite é maior."
    assert normalizar("Art. 6 o -A. Texto.") == "Art. 6º-A. Texto."
    assert normalizar("§ 2 o Texto.") == "§ 2º Texto."
    assert (
        normalizar("(Redação dada pela Lei n o 15.270, de 2025)")
        == "(Redação dada pela Lei nº 15.270, de 2025)"
    )
    assert normalizar("LEI N o 9.250, DE") == "LEI Nº 9.250, DE"
    assert normalizar("o artigo 10 o prevê") == "o artigo 10 o prevê"


def test_anotacao_com_ordinal_em_tag_minusculo() -> None:
    d = _urns(
        _html(
            "<strike>Art. 5º Redação antiga.</strike>",
            "Art. 5º Em 2025 o limite muda. (Redação dada pela Lei n<sup>o</sup> 15.270, de 2025)",
            "Art. 6º-A Incluído. (Incluído pela Lei n<sup>o</sup> 15.270, de 2025)",
        )
    )
    atual = d[f"{URN}!art5_cpt"]
    assert "Em 2025 o limite" in atual.texto  # type: ignore[attr-defined]
    assert atual.ano_inicio == 2026  # type: ignore[attr-defined]
    assert d[f"{URN}!art6-A_cpt"].ano_inicio == 2026  # type: ignore[attr-defined]
    assert [a.lei_numero for a in atual.anotacoes] == ["15270"]  # type: ignore[attr-defined]


def test_riscado_com_ordinal_em_tag_na_anotacao_nao_gera_falsa_colisao() -> None:
    d = _urns(
        _html(
            "<strike>Art. 5º Redação A.</strike>",
            "<strike>Art. 5º Redação B.</strike> (Redação dada pela Lei N<sup>o</sup> 14.754, de 2023)",
            "Art. 5º Redação C. (Redação dada pela Lei N<sup>o</sup> 15.270, de 2025)",
        )
    )
    assert d[f"{URN}!art5_cpt@redacao2"].ano_inicio == 2024  # type: ignore[attr-defined]
    assert d[f"{URN}!art5_cpt"].ano_inicio == 2026  # type: ignore[attr-defined]


# Lei ALTERADORA sintética (formato da Lei nº 15.270/2025): artigos próprios e blocos citados
# com o texto novo de outra lei, entre aspas, que NÃO viram dispositivo desta lei (ADR 0005).
HTML_ALTERADORA = """<html><body>
<p>LEI Nº 15.270, DE 26 DE NOVEMBRO DE 2025</p>
<p>Art. 1º Esta Lei altera a Lei nº 9.250, de 26 de dezembro de 1995.</p>
<p>Art. 2º A Lei nº 9.250, de 26 de dezembro de 1995, passa a vigorar com as seguintes alterações:</p>
<p>“ Art. 3º-A . Artigo novo citado, primeiro bloco.</p>
<p>§ 1º Parágrafo do artigo citado.</p>
<p>Art. 6º-A . Outro artigo citado no mesmo bloco.</p>
<p>§ 1º Mesmo rótulo de parágrafo, ainda dentro das aspas.”</p>
<p>“Art. 10. ...................................................................</p>
<p>.................................................................................. ” (NR)</p>
<p>“Art. 16-A . Bloco de um parágrafo só.” (NR)</p>
<p>Art. 3º Esta Lei entra em vigor na data de sua publicação.</p>
<p>Parágrafo único. Parágrafo próprio da lei alteradora.</p>
<p>Brasília, 26 de novembro de 2025.</p>
</body></html>""".encode("cp1252")


def test_lei_alteradora_so_tem_os_proprios_artigos() -> None:
    urn = "urn:lex:br:federal:lei:2025-11-26;15270"
    ds = {d.urn.split("!")[1] for d in dispositivos(HTML_ALTERADORA, urn, "Lei nº 15.270/2025")}
    assert ds == {"art1_cpt", "art2_cpt", "art3_cpt", "art3_par1u"}  # sem colisão nem citado


def _alteradora(*meio: str) -> bytes:
    corpo = "".join(f"<p>{p}</p>" for p in ("Art. 1º Abertura.", *meio, "Art. 2º Próprio.",
                                            "Art. 3º Próprio."))  # fmt: skip
    return (
        f"<html><body><p>LEI Nº 15.270, DE 26 DE NOVEMBRO DE 2025</p>{corpo}</body></html>".encode(
            "cp1252"
        )
    )


@pytest.mark.parametrize(
    "meio",
    [
        ("“Art. 16-A. Citação.” (NR).",),  # pontuação depois da marca
        ("“Art. 16-A. Citação.” (<span>NR</span>)",),  # marca em tag: "( NR )"
        ("“Art. 16-A. Citação.", "”"),  # aspa curva sozinha no próprio parágrafo
        ('"Art. 16-A. Citação.', '"'),  # aspas retas, a de fecho sozinha
        ('"Art. 16-A. Citação.', '" (NR)'),  # aspa reta sozinha com a marca
        ('"Art. 16-A. Citação.', '" ( NR ).'),  # com a marca em tag e ponto final
        ('"Art. 16-A. Citação." (NR)', '"Art. 16-B. Outra." (NR)'),  # dois blocos fechados
        ("“Art. 16-A. Citação com termo “Receita”.", "§ 1º Segue citado.” (NR)"),
    ],
)
def test_artigos_proprios_depois_da_citacao_ficam(meio: tuple[str, ...]) -> None:
    urn = "urn:lex:br:federal:lei:2025-11-26;15270"
    ds = {d.urn.split("!")[1] for d in dispositivos(_alteradora(*meio), urn, "L")}
    assert ds == {"art1_cpt", "art2_cpt", "art3_cpt"}


@pytest.mark.parametrize(
    "meio",
    [
        ("“Art. 16-A. Citação sem fecho.",),  # aberta até o fim da lei
        ("“Art. 16-A. Fecho não reconhecido”", "“Art. 16-B. Outra citação.” (NR)"),
        # aspas retas: o fecho no fim do SEGUNDO bloco não fecha o primeiro (art. 2º no meio)
        ('"Art. 16-A. Citação"', "Art. 2-A Próprio.", '"Art. 16-B. Outra citação." (NR)'),
        ('"Art. 16-A. Citação', "Art. 2-A Próprio.", '"Art. 16-B. Outra citação." (NR)'),
    ],
)
def test_citacao_aberta_aborta_a_leitura(meio: tuple[str, ...]) -> None:
    with pytest.raises(CitacaoAbertaError):
        dispositivos(_alteradora(*meio), "urn:lex:br:federal:lei:2025-11-26;15270", "L")


def _rotulo_repetido(*paragrafos: str) -> bytes:
    corpo = "".join(f"<p>{p}</p>" for p in paragrafos)
    meta = '<meta http-equiv="Content-Type" content="text/html; charset=windows-1252">'
    return (
        f"<html><head>{meta}</head><body><p>LEI Nº 9.250, DE 26 DE DEZEMBRO DE 1995</p>"
        f"{corpo}</body></html>"
    ).encode("cp1252")


def test_redacoes_nao_riscadas_vale_a_de_anotacao_mais_recente() -> None:
    # formato da 9.250 compilada: a alínea da MP e a da lei de conversão, as duas sem risco,
    # e uma terceira redação posterior; a vigente é a de 2015
    html = _rotulo_repetido(
        "Art. 4º Caput.", "III - inciso:",
        "h) Versão da lei de conversão. (Incluído pela Lei nº 12.469, de 2011)",
        "h) Versão com vide. (Incluído pela Lei nº 12.469, de 2011) (Vide Medida Provisória nº 644, de 2014)",
        "h) Versão atual. (Redação dada pela Lei nº 13.149, de 2015)",
        "i) Lei de conversão, mesmo ano. (Incluído pela Lei nº 12.715, de 2012)",
        "i) MP depois no texto. (Incluído pela Medida Provisória nº 563, de 2012)",
    )  # fmt: skip
    ds = {d.urn.split("!")[1]: d for d in dispositivos(html, URN, ROTULO)}
    h = ds["art4_cpt_inc3_ali8"]
    assert (h.situacao, h.ano_inicio, h.ano_fim) == ("vigente", 2016, None)
    assert "Versão atual" in h.texto
    anteriores = [ds[f"art4_cpt_inc3_ali8@redacao{n}"] for n in (1, 2)]
    assert all(a.situacao == "redacao_anterior" for a in anteriores)
    assert anteriores[-1].ano_fim == 2015  # termina no ano da redação seguinte
    i = ds["art4_cpt_inc3_ali9"]  # mesmo ano: a lei de conversão vale sobre a MP, em qualquer ordem
    assert "Lei de conversão" in i.texto
    assert ds["art4_cpt_inc3_ali9@redacao1"].situacao == "redacao_anterior"


def test_redacoes_nao_riscadas_sem_ano_de_anotacao_continuam_abortando() -> None:
    html = _rotulo_repetido("Art. 1º Caput.", "§ 1º Um texto.", "§ 1º Outro texto.")
    with pytest.raises(ColisaoDeRedacaoError):
        dispositivos(html, URN, ROTULO)


def test_revogacao_em_linha_propria_prevalece_sobre_a_inclusao_anterior() -> None:
    # caso exato do review do Lince no #175: dois parágrafos sem risco do mesmo rótulo
    for revogacao in ("§ 1º (Revogado pela Lei nº 15.270, de 2025)", "§ 1º (Revogado)"):
        html = _rotulo_repetido(
            "Art. 1º Caput.", "§ 1º A. (Incluído pela Lei nº 12.469, de 2011)", revogacao
        )
        ds = {d.urn.split("!")[1]: d for d in dispositivos(html, URN, ROTULO)}
        principal = ds["art1_par1"]
        assert principal.situacao == "revogado", revogacao
        assert any(a.tipo == "revogacao" for a in principal.anotacoes)  # o ALTERA vai nela
        assert ds["art1_par1@redacao1"].situacao == "redacao_anterior"
    ds = {d.urn.split("!")[1]: d for d in dispositivos(_rotulo_repetido(
        "Art. 1º Caput.", "§ 1º (Revogado pela Lei nº 15.270, de 2025)",
        "§ 1º A. (Incluído pela Lei nº 12.469, de 2011)",  # ordem inversa no texto: igual
    ), URN, ROTULO)}  # fmt: skip
    assert (ds["art1_par1"].situacao, ds["art1_par1"].ano_fim) == ("revogado", 2025)


def test_reinclusao_comprovadamente_posterior_a_revogacao_vale() -> None:
    html = _rotulo_repetido(
        "Art. 1º Caput.", "§ 1º (Revogado pela Lei nº 13.000, de 2014)",
        "§ 1º Reincluído. (Incluído pela Lei nº 14.754, de 2023)",
    )  # fmt: skip
    ds = {d.urn.split("!")[1]: d for d in dispositivos(html, URN, ROTULO)}
    assert (ds["art1_par1"].situacao, ds["art1_par1"].ano_inicio) == ("vigente", 2024)
    assert "Reincluído" in ds["art1_par1"].texto


@pytest.mark.parametrize(
    "paragrafos",
    [
        # revogação e redação no mesmo ano: não há como ordenar
        (
            "§ 1º (Revogado pela Lei nº 15.270, de 2025)",
            "§ 1º B. (Redação dada pela Lei nº 15.271, de 2025)",
        ),
        # duas leis do mesmo ano, mesmo instrumento
        (
            "§ 1º A. (Redação dada pela Lei nº 15.270, de 2025)",
            "§ 1º B. (Redação dada pela Lei nº 15.271, de 2025)",
        ),
    ],
)
def test_colisao_ambigua_aborta_com_o_rotulo(paragrafos: tuple[str, ...]) -> None:
    with pytest.raises(ColisaoDeRedacaoError, match="art1_par1"):
        dispositivos(_rotulo_repetido("Art. 1º Caput.", *paragrafos), URN, ROTULO)


def test_vale_o_ano_mais_recente_da_linha() -> None:
    # sugestão do Lince: inclusão de 2010 e nova redação de 2024 na MESMA linha vencem 2018
    html = _rotulo_repetido(
        "Art. 1º Caput.",
        "§ 1º Duas anotações. (Incluído pela Lei nº 12.000, de 2010) (Redação dada pela Lei nº 14.000, de 2024)",
        "§ 1º Uma anotação. (Redação dada pela Lei nº 13.500, de 2018)",
    )  # fmt: skip
    ds = {d.urn.split("!")[1]: d for d in dispositivos(html, URN, ROTULO)}
    assert "Duas anotações" in ds["art1_par1"].texto
    assert ds["art1_par1"].ano_inicio == 2025
