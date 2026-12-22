from __future__ import annotations

from irpf_ai.pipelines.extracao.legislacao import dispositivos, romano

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
