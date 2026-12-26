"""Citação de norma na prosa (#250): a espécie do ato, o número, o ano e o artigo saem juntos, só
pelo marcador do fato."""

import re
import unicodedata
from itertools import product
from typing import Any

import pytest

from irpf_ai.agents.answer.explicacao import (
    AfirmacaoGerada,
    Conferida,
    conferir_frase,
    valores_do_fato,
)
from irpf_ai.agents.answer.normas import NORMA, palavras_legais
from irpf_ai.agents.contract import ClaimOut
from irpf_ai.pipelines.extracao.legislacao import dispositivos

# HTML SINTÉTICO no formato do texto compilado, com todos os níveis que viram referência.
HTML = """<html><body>
<p>Art. 1º Caput.</p>
<p>§ 1º Parágrafo.</p>
<p>I - inciso do parágrafo;</p>
<p>a) alínea do inciso do parágrafo.</p>
<p>§ 1º-A Parágrafo com letra.</p>
<p>Art. 2º Caput:</p>
<p>XIV - inciso;</p>
<p>h) alínea.</p>
<p>1. item da alínea, que hoje não vira referência (#220).</p>
<p>XIV-A - inciso com letra.</p>
<p>Parágrafo único. Texto.</p>
<p>Art. 6º-A Artigo com letra. <a href="x">(Incluído pela Lei nº 15.270, de 2025)</a></p>
<p>Art. 40. Caput.</p>
<p><strike>§ 10. Redação antiga.</strike></p>
<p>§ 10. Redação nova. <a href="x">(Redação dada pela Lei nº 15.270, de 2025)</a></p>
</body></html>"""

# Como as fontes públicas da Receita citam, no texto corrido.
NO_TEXTO = [
    "Lei nº 9.250, de 26/12/1995",
    "Lei nº 9.250, de 26 de dezembro de 1995",
    "Lei nº 14.754, de 2023",
    "Lei 14.754/2023",
    "Lei 14.754, de 2023",
    "Lei Complementar nº 123, de 14 de dezembro de 2006, art. 17, inciso II",
    "Decreto nº 9.580, de 22 de novembro de 2018, art. 73, § 1º, inciso I, alínea “b”, item 1",
    "Decreto-Lei nº 5.452, de 1º de maio de 1943",
    "Medida Provisória nº 2.158-35, de 24 de agosto de 2001, art. 61",
    "MP nº 1.171/2023",
    "Instrução Normativa SRF nº 208, de 27 de setembro de 2002, art. 21, caput",
    "IN RFB nº 2.180, de 2024",
    "IN RFB 2.180 de 2024",
    "IN SRF nº 84/2001, art. 3º",
    "IN SRF 84/2001",
    "Portaria Conjunta RFB/PGFN nº 1.751, de 2 de outubro de 2014",
    "Resolução CVM nº 175, de 2022",
    "Ato Declaratório Interpretativo SRF nº 26, de 26 de dezembro de 2003",
    "Ato Declaratório Normativo Cosit nº 22, de 1996",
    "Ato Declaratório Executivo RFB nº 1, de 2024",
    "Parecer Normativo CST nº 129, de 13 de setembro de 1973",
    "Parecer SEI Nº 15.926/2022/ME",
    "Solução de Consulta Interna Cosit nº 23, de 30 de agosto de 2013",
    "Solução de Consulta Cosit nº 70, de 28 de março de 2014, art. 1º",
    "Solução de Divergência Cosit nº 1, de 2017",
    "Emenda Constitucional nº 103, de 2019",
    "Lei nº 10.406, de 2002, art. 1.725",
    # o artigo antes do ato
    "art. 6º da Lei nº 7.713, de 22 de dezembro de 1988",
    "art. 6º, inciso XX, da Lei nº 7.713, de 1988",
    "art. 6º-A, § 3º, da Lei nº 9.250/1995",
    "art. 10 da Instrução Normativa RFB nº 81/2001",
    "art. 35 do Decreto nº 9.580, de 2018",
]


def test_toda_referencia_que_o_pipeline_grava_e_um_valor_so() -> None:
    """Contrato com a carga da legislação: mudou o formato da referência, muda a gramática."""
    referencias = [d.referencia for d in dispositivos(HTML, "urn", "Lei nº 9.250/1995")]
    assert len(referencias) >= 14
    assert "Lei nº 9.250/1995, art. 1º, § 1º, I, a" in referencias
    assert "Lei nº 9.250/1995, art. 40, § 10 (redação anterior)" in referencias
    for referencia in referencias:
        fato = f"Fundamenta V15: {referencia} (Lei nº 9.250, de 26/12/1995), dispositivo."
        assert valores_do_fato(fato) == [referencia, "Lei nº 9.250, de 26/12/1995"]


@pytest.mark.parametrize("citacao", NO_TEXTO)
def test_a_citacao_do_texto_corrido_e_um_valor_so(citacao: str) -> None:
    assert re.fullmatch(NORMA, citacao)
    for antes, depois in (
        ("A regra vem de ", "."),
        ("(", ")"),
        ("Conforme a ", ", e o contribuinte"),
    ):
        assert valores_do_fato(f"{antes}{citacao}{depois}") == [citacao]
    # o espaço que não quebra linha também separa
    assert valores_do_fato(citacao.replace(" ", "\u00a0")) == [citacao.replace(" ", "\u00a0")]


@pytest.mark.parametrize(
    ("texto", "valores"),
    [
        # o que vem depois da citação não é dela
        ("Pela Lei nº 9.250/1995, art. 16-A, a V15 pede 2 documentos.",
         ["Lei nº 9.250/1995, art. 16-A", "2"]),
        ("Pela Lei nº 9.250/1995, V15 e V14 pedem ata.", ["Lei nº 9.250/1995"]),
        ("Lei nº 9.250/1995, art. 8º, II, e depois o § 2º.", ["Lei nº 9.250/1995, art. 8º, II", "2º"]),
        ("Lei nº 9.250/1995, art. 8º, Cada item é conferido.", ["Lei nº 9.250/1995, art. 8º"]),
        ("Lei nº 9.250, de 10 dependentes.", ["Lei nº 9.250", "10"]),
        # a alínea antes de "e" é da citação, e o artigo ou a conjunção não é
        ("Lei nº 9.250/1995, art. 8º, II, b e Lei nº 7.713/1988.",
         ["Lei nº 9.250/1995, art. 8º, II, b", "Lei nº 7.713/1988"]),
        ("Lei nº 9.250/1995, art. 8º, II, a e Lei nº 7.713/1988.",
         ["Lei nº 9.250/1995, art. 8º, II, a", "Lei nº 7.713/1988"]),
        ("A Lei nº 9.250/1995, art. 8º, II, d fundamenta.", ["Lei nº 9.250/1995, art. 8º, II, d"]),
        ("Lei nº 9.250/1995, art. 8º, bens.", ["Lei nº 9.250/1995, art. 8º"]),
        # duas citações são duas
        ("Lei nº 9.250/1995, art. 8º; Decreto nº 9.580, de 2018, art. 73.",
         ["Lei nº 9.250/1995, art. 8º", "Decreto nº 9.580, de 2018, art. 73"]),
        # nem é cortada no meio do número: o art. 12 seria outro
        ("Lei nº 9.250/1995, art. 12-ABC.", ["Lei nº 9.250/1995", "12"]),
        # sem número, a palavra não é citação
        ("A lei pede 2 documentos.", ["2"]),
        ("Segundo a lei, 10 itens.", ["10"]),
        ("O decreto 10 dias depois.", ["10"]),
        ("Código 99 e lei.", ["99"]),
        # "in" e "mp" só são siglas em maiúsculas, e palavra inteira
        ("Pagamento in 81/2001.", ["81", "2001"]),
        ("PER/DCOMP nº 123/2024.", ["123/2024"]),
    ],
)  # fmt: skip
def test_onde_a_citacao_termina(texto: str, valores: list[str]) -> None:
    assert valores_do_fato(texto) == valores


@pytest.mark.parametrize(
    ("texto", "palavras"),
    [
        ("A lei e as leis", {"lei"}),
        ("LEI, Decreto-Lei e DL", {"lei", "decreto_lei"}),
        ("Decreto\u2011Lei", {"decreto_lei"}),  # hífen que não quebra linha
        ("lei complementar, LC", {"lei_complementar"}),
        ("Instruções Normativas e a instrução", {"instrucao"}),
        ("medida provisória, MP", {"medida_provisoria"}),
        ("Portarias, resolução, atos declaratórios e pareceres",
         {"portaria", "resolucao", "ato_declaratorio", "parecer"}),
        ("solução de consulta e solução de divergência", {"solucao"}),
        ("emenda constitucional", {"emenda"}),
        ("Constituição Federal", {"constituicao"}),
        ("base na Constituição", {"constituicao"}),
        ("Regulamento, Código Tributário Nacional, súmula", {"regulamento", "codigo", "sumula"}),
        # cada sigla
        ("na IN", {"instrucao"}),
        ("nas INs", {"instrucao"}),
        ("na MP", {"medida_provisoria"}),
        ("nas MPs", {"medida_provisoria"}),
        ("na LC", {"lei_complementar"}),
        ("no DL", {"decreto_lei"}),
        ("na EC", {"emenda"}),
        ("na CF", {"constituicao"}),
        ("no CTN", {"codigo"}),
        ("no RIR", {"regulamento"}),
        ("no §", {"paragrafo"}),
        ("art. 1º, artigos, parágrafo único, incisos, alínea e caput",
         {"artigo", "paragrafo", "inciso", "alinea", "caput"}),
        ("arts. 1º e seguintes", {"artigo", "seguintes"}),
        # palavra comum que não é espécie nem parte de norma
        ("in natura, mp3, o ato societário, a medida, o código do DARF e a solução", set()),
        ("a resolução das pendências, a constituição da empresa e os documentos seguintes", set()),
        ("leitura, leilão, decretado, artístico, a legislação e o dispositivo", set()),
    ],
)  # fmt: skip
def test_palavras_que_so_a_citacao_diz(texto: str, palavras: set[str]) -> None:
    assert palavras_legais(texto) == palavras


# ---------------------------------------------------------------------------- na frase do modelo


def _fato(texto: str) -> ClaimOut:
    return ClaimOut(texto=texto, citacoes=["Consulta:1"], natureza="fato_grafo", origem="codigo")


def _base(citacao: str) -> list[ClaimOut]:
    return [
        _fato("V15 (completude), “Rendimentos altos”: rendimentos acima de R$ 600 mil no ano."),
        _fato(f"Fundamenta V15: {citacao} (Lei nº 9.250, de 26/12/1995), dispositivo."),
    ]


LEI = "Lei nº 9.250/1995, art. 16-A"
BASE = _base(LEI)


def conferir(texto: str, fatos: list[ClaimOut] = BASE, apontados: Any = (2,)) -> Conferida:
    return conferir_frase(AfirmacaoGerada(texto=texto, fatos=list(apontados)), fatos)


@pytest.mark.parametrize("citacao", [LEI, *NO_TEXTO])
def test_o_codigo_poe_a_citacao_inteira_na_frase(citacao: str) -> None:
    for molde in ("A V15 se fundamenta na {}.", "A V15 tem base legal: {} ({{F2.v2}}).",
                  "A {}, fundamenta a V15.", "Conforme {}, a V15 trata de rendimentos."):  # fmt: skip
        frase = molde.format("{F2.v1}").replace("{{", "{").replace("}}", "}")
        c = conferir(frase, _base(citacao), [1, 2])
        assert c.problemas == (), (c.texto, c.problemas)
        assert citacao in c.texto


@pytest.mark.parametrize(
    "texto",
    [
        "A V15 é fundamentada na {F2.v1}.",
        "A V15 também é fundamentada em {F2.v1}.",
        "A V15 se fundamenta na {F2.v1} (dispositivo da {F2.v2}).",
        "A {F2.v1} e a {F2.v2} fundamentam a V15.",
        "{F2.v1} fundamenta a V15.",
        "A fundamentação da V15 está na {F2.v1}.",
        "O fundamento legal da V15 é a {F2.v1}.",
        "A V15 tem como base legal a {F2.v1}.",
        "A V15 é baseada na {F2.v1}.",
        "A V15 se baseia na {F2.v1}.",
        "A V15 se apoia na {F2.v1}.",
        "A V15 está prevista na {F2.v1}.",
        # o que se diz da verificação vem do fato dela, que a frase também aponta
        "A V15 trata de rendimentos acima de {F1.v1} no ano e se fundamenta na {F2.v1}.",
    ],
)
def test_o_que_se_diz_da_norma(texto: str) -> None:
    c = conferir(texto)
    assert c.problemas == (), (c.texto, c.problemas)


def test_o_verbo_vale_mesmo_quando_o_fato_diz_de_outro_jeito() -> None:
    assert conferir("A V14 se fundamenta na {F1.v1}.", BASES[:1], [1]).problemas == ()


def test_o_que_a_frase_diz_junto_da_norma_esta_nos_fatos_apontados() -> None:
    texto = "Conforme a {F2.v1}, a V15 trata de rendimentos."
    assert conferir(texto, apontados=[1, 2]).problemas == ()
    assert conferir(texto, apontados=[2]).problemas != ()


ESPECIES = [
    "Lei", "Lei Complementar", "Decreto", "Decreto-Lei", "Instrução Normativa", "IN", "IN RFB",
    "Medida Provisória", "MP", "Portaria", "Resolução", "Ato Declaratório Interpretativo",
    "Parecer Normativo", "Solução de Consulta Cosit", "Emenda Constitucional", "Regulamento",
    "Código Tributário Nacional", "Súmula",
]  # fmt: skip


@pytest.mark.parametrize("especie", ESPECIES)
def test_especie_escrita_pelo_modelo_reprova(especie: str) -> None:
    """Coruja no #226: "Decreto nº 9.250/1995" e "IN RFB nº 9.250/1995" passavam, e o fato diz Lei.
    A espécie certa também reprova: ela só sai pelo marcador."""
    sigla = especie.split()[0].isupper()  # ninguém escreve "in rfb"
    for forma in (especie, especie.upper(), especie if sigla else especie.lower()):
        for molde in (
            "A V15 se fundamenta no {e} nº {{F2.v1}}.",
            "A V15 se fundamenta na {e} {{F2.v1}}.",
            "A V15 se fundamenta na {e}, {{F2.v1}}.",
            "A V15 se fundamenta na {{F2.v1}}, {e} em vigor.",
            "O {e} que fundamenta a V15 é a {{F2.v1}}.",
            "A V15 tem base no {e} ({{F2.v2}}).",
        ):
            c = conferir(molde.format(e=forma))
            assert c.problemas, c.texto


@pytest.mark.parametrize(
    "texto",
    [
        # sigla, abreviação e rótulo colados ao marcador
        "A V15 se fundamenta no Dec. {F2.v1}.",
        "A V15 se fundamenta na norma {F2.v1}.",
        "A V15 se fundamenta na RFB {F2.v1}.",
        "A V15 se fundamenta no nº {F2.v1}.",
        "A V15 se fundamenta na {F2.v1}, nº.",
        "A V15 se fundamenta no n° {F2.v1}.",
        "A V15 se fundamenta no nó {F2.v1}.",
        # espécie abreviada, com ponto, ou que a lista de espécies não tem
        "A V15 tem base no Dec. ({F2.v2}).",
        "A V15 tem base em I.N. ({F2.v2}).",
        "A V15 tem base na Med. Prov. ({F2.v2}).",
        "A V15 tem base na in rfb ({F2.v2}).",
        "A V15 tem base na Constituição e na {F2.v1}.",
        "A V15 tem base na Circular ({F2.v2}).",
        "A V15 se fundamenta na {F2.v1}; é um Dec. em vigor.",
        "A V15 se fundamenta no Decr\u0435to {F2.v1}.",  # um dos dois é cirílico
        # o dispositivo também não é do modelo
        "A V15 se fundamenta no art. {F2.v1}.",
        "A V15 se fundamenta no § {F2.v1}.",
        "A V15 se fundamenta no caput da {F2.v1}.",
        "A V15 se fundamenta no parágrafo único da {F2.v1}.",
        "A V15 se fundamenta no inciso II da {F2.v1}.",
        "A V15 se fundamenta na {F2.v1}, inciso II.",
        "A V15 se fundamenta na {F2.v1}, alínea b.",
        "A V15 se fundamenta na {F2.v1} e seguintes.",
        # nem o que emenda na citação e a muda
        "A V15 se fundamenta na {F2.v1}, II.",
        "A V15 se fundamenta na {F2.v1}, § único.",
        "A V15 se fundamenta na {F2.v1}, b.",
        "A V15 se fundamenta na {F2.v1}-B.",
        "A V15 se fundamenta na {F2.v1}/SP.",
        "A V15 se fundamenta na {F2.v1} b.",
        "A V15 se fundamenta na {F2.v1} (a).",
        "A V15 se fundamenta na {F2.v1} “a”.",
        "A V15 se fundamenta na {F2.v1} a.",
        "A V15 se fundamenta na {F2.v1} e",
        "A V15 se fundamenta na {F2.v1} e II.",
        "A V15 se fundamenta na {F2.v1} c/c II.",
        "A V15 se fundamenta na {F2.v1}, inc. II.",
        "A V15 se fundamenta na {F2.v1}, par. único.",
        "A V15 se fundamenta na {F2.v1} (revogada).",
        "A V15 se fundamenta na {F2.v1} estadual.",
        "A V15 se fundamenta no anexo da {F2.v1}.",
        "A V15 se fundamenta na {F2.v1} (redação anterior).",
        "A V15 se fundamenta na {F2.v2}, art. 16-A.",
    ],
)
def test_nada_se_cola_a_citacao(texto: str) -> None:
    c = conferir(texto)
    assert c.problemas, c.texto


# A V15 como o grafo a fundamenta: dois dispositivos, e o segundo termina no parágrafo (golden).
V15 = [
    _fato(
        "V15 (completude), “Rendimentos altos: sinalização e documentos”: contribuinte com"
        " rendimentos acima de R$ 600 mil no ano precisa dos documentos."
    ),
    _fato("Fundamenta V15: Lei nº 9.250/1995, art. 16-A (Lei nº 9.250, de 26/12/1995), dispositivo."),
    _fato(
        "Fundamenta V15: Lei nº 9.250/1995, art. 16-A, § 1º (Lei nº 9.250, de 26/12/1995),"
        " dispositivo."
    ),
]  # fmt: skip
DELIMITADORES = [
    "'{}'", "\u2018{}\u2019", "\u00b4{}\u00b4", "`{}`", '"{}"', "“{}”", "„{}“", "«{}»",
    "\u2039{}\u203a", "[{}]", "({})", "<{}>", "*{}*", "_{}_", "( {} )", "[ {} ]", "“ {} ”", "' {} '",
    "«\u00a0{}\u00a0»", "{})", "{}.", "{}:", "/{}", "-{}", "\u2013{}", "\u2013 {}", "+{}", "{}\u200b", "{}",
]  # fmt: skip


@pytest.mark.parametrize("delimitador", DELIMITADORES)
def test_letra_sozinha_junto_da_norma_e_alinea(delimitador: str) -> None:
    """Coruja no #255: "art. 16-A, § 1º, 'a'" saía com as citações do § 1º. "A", "e" e "o" só são
    artigo ou conjunção quando o que vem depois mostra isso."""
    for letra, molde in product("aeoàbiAE", (
        "A V15 se fundamenta na {{F3.v1}}, {}.",
        "A V15 se fundamenta na {{F3.v1}} {}.",
        "A V15 se fundamenta na {{F3.v1}}, {}, dispositivo.",
        "A V15 se fundamenta na {{F3.v1}} ({}).",
        "A V15 se fundamenta na {} da {{F3.v1}}.",
        "A V15 se fundamenta na {{F2.v1}}, {} e na {{F3.v1}}.",
        "A V15 se fundamenta na {{F2.v1}} e {} na {{F3.v1}}.",
        "A {{F3.v1}}, {}, fundamenta a V15.",
        "A {{F3.v1}}, {} fundamenta a V15.",
        "Conforme a {{F3.v1}}, {}, a V15 se fundamenta.",
    )):  # fmt: skip
        c = conferir(molde.format(delimitador.format(letra)), V15, [2, 3])
        assert c.problemas, c.texto


@pytest.mark.parametrize(
    "texto",
    [
        "A V15 se fundamenta na {F3.v1}, a dispositivo.",
        "A V15 se fundamenta na {F3.v1}, a contribuinte.",
        "A V15 se fundamenta na {F3.v1}, a acima do ano.",
        "A V15 se fundamenta na {F3.v1}, a com a {F2.v1}.",
        "A V15 se fundamenta na {F3.v1}, a a V15.",
        "A V15 se fundamenta na {F3.v1}, a e o dispositivo.",
        "A V15 se fundamenta na {F3.v1}, e o dispositivo.",
        "A V15 se fundamenta na {F2.v1} e a na {F3.v1}.",
        "A V15 se fundamenta na a da {F3.v1}.",
        "A V15 se fundamenta no o do dispositivo da {F3.v1}.",
        "A V15 se fundamenta na e {F3.v1}.",
        "A V15 se fundamenta no e {F3.v1}.",
        "A V15 se fundamenta pela e {F3.v1}.",
        "A V15 se fundamenta em a {F3.v1}.",
        "A V15 se fundamenta por e {F3.v1}.",
        "A V15 se fundamenta à e {F3.v1}.",
        "A V15 se fundamenta ao e {F3.v1}.",
        "A V15 trata de a {F3.v1}.",
        "Na a {F3.v1}, a V15 se fundamenta.",
        "Conforme a {F3.v1}-a V15 se fundamenta.",
        "Conforme a {F3.v1}.a V15 se fundamenta.",
        "A V15 se fundamenta na {F2.v1}/{F3.v1}.",
        "A base da e {F3.v1} é da V15.",
        "A e {F3.v1} fundamenta a V15.",
        "A V15 se fundamenta na {F2.v1}: e fundamenta a {F3.v1}.",
        "A V15 se fundamenta, e da {F3.v1}.",
        "Na {F3.v1}, e a V15 se fundamenta.",
        "Na {F3.v1}, e se fundamenta a V15.",
        "A {F3.v1}, e fundamenta a V15.",
        "A V15 se fundamenta na {F3.v1}, 'é'.",
        "A V15 se fundamenta na {F3.v1}, ⓐ.",
        "A V15 se fundamenta na {F3.v1} + {F2.v1}.",
        "A V15 se fundamenta na {F3.v1}, ª.",
        "A V15 se fundamenta na {F3.v1}, \u0430 V15.",  # "a" cirílico
        "A V15 se fundamenta na {F3.v1}, A V15.",
    ],
)
def test_letra_que_nao_liga_nada_reprova(texto: str) -> None:
    c = conferir(texto, V15, [1, 2, 3])
    assert c.problemas, c.texto


@pytest.mark.parametrize(
    "texto",
    [
        "A V15 se fundamenta na {F3.v1}.",
        "A V15 se fundamenta na {F2.v1} e na {F3.v1}.",
        "A V15 é fundamentada por {F2.v1} e {F3.v1}.",
        "A V15 é fundamentada em {F2.v1} e em {F3.v1}.",
        "A V15 é fundamentada pela {F2.v1} ({F2.v2}) e pela {F3.v1} ({F3.v2}).",
        "A V15 é fundamentada na {F2.v1}, e também na {F3.v1}.",
        "A V15 é fundamentada na {F2.v1} (e na {F3.v1}).",
        "A V15 é fundamentada pelo {F2.v1} e pelo {F3.v1}.",
        "A V15 é fundamentada por {F2.v1} e por {F3.v1}.",
        "A V15 é fundamentada no {F2.v1} e no {F3.v1}.",
        "O {F2.v1} e o {F3.v1} fundamentam a V15.",
        "A {F2.v1} e a {F3.v1} fundamentam a V15.",
        "A fundamentação da V15 está na {F2.v1} e na {F3.v1}.",
        "Conforme a {F3.v1}, a regra tem fundamento, e a fundamentação é da V15.",
        "A V15 recebe o contribuinte, conforme a {F3.v1}.",
        "Conforme a {F3.v1}, a V15 se fundamenta.",
        "Conforme a {F3.v1}, a verificação V15 é fundamentada.",
        "A V15 é fundamentada na {F2.v1}; a V15 também se fundamenta na {F3.v1}.",
        "A V15 se fundamenta na {F2.v1}. A V15 também se fundamenta na {F3.v1}.",
        "O fundamento da V15 é a {F3.v1}.",
        "A V15 fundamenta-se na {F3.v1}.",
        "A V15 trata da sinalização e dos documentos, e se fundamenta na {F3.v1}.",
        "A V15 trata do contribuinte, e a base é a {F3.v1}.",
        "A V15, “Rendimentos altos: sinalização e documentos”, é fundamentada na {F3.v1}.",
        'A V15, "Rendimentos altos: sinalização e documentos", é fundamentada na {F3.v1}.',
        "A V15 se fundamenta\u00a0na {F2.v1} e\u00a0na {F3.v1}.",
    ],
)
def test_artigo_e_conjuncao_continuam_valendo_junto_da_norma(texto: str) -> None:
    c = conferir(texto, V15, [1, 2, 3])
    assert c.problemas == (), (c.texto, c.problemas)


def test_artigo_antes_de_palavra_vale_quando_o_fato_diz_o_par() -> None:
    fatos = [
        *_base(LEI),
        _fato("V15 compara o saldo, a renda e a compra com os documentos de suporte."),
    ]
    assert conferir("A V15 compara o saldo, conforme a {F2.v1}.", fatos, [3]).problemas == ()
    assert conferir("Conforme a {F2.v1}, a renda é da V15.", fatos, [3]).problemas == ()
    for solta in ("a saldo", "a com o saldo"):
        c = conferir(f"A V15 se fundamenta na {{F2.v1}}, {solta}.", fatos, [3])
        assert c.problemas, c.texto


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        # o número junto da norma é o item dela
        ("A V15 se fundamenta na {F2.v1}, {F3.v1}.", False),
        ("A V15 se fundamenta na {F2.v1} {F3.v1}.", False),
        ("A V15 se fundamenta na {F2.v1} ({F3.v1}).", False),
        ("A V15 se fundamenta na {F2.v1}, {F3.v1} e {F2.v2}.", False),
        ("A V15 se fundamenta no {F3.v1} da {F2.v1}.", False),
        ("A V15 se fundamenta no {F3.v1}, da {F2.v1}.", False),
        ("A V15 se fundamenta no {F3.v1} de {F2.v1}.", False),
        # longe dela, é só um número
        ("A V15 pede {F3.v1} documentos, na {F2.v1}.", True),
        ("A V15, na {F2.v1}, pede {F3.v1} documentos.", True),
    ],
)
def test_numero_colado_a_norma_e_o_item_dela(texto: str, passa: bool) -> None:
    fatos = [*_base(LEI), _fato("V15 pede 2 documentos no ano.")]
    c = conferir(texto, fatos, [2, 3])
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


# O espaço comum repetido, com o que não quebra linha e os outros que o leitor vê como um só.
ESPACOS = [
    "  ", "   ", " \u00a0", "\u00a0 ", "\u00a0\u00a0", "\u202f ", "\t", "\n", " \n", "\u2009 ", "\x85",
]  # fmt: skip


@pytest.mark.parametrize("espaco", ESPACOS)
@pytest.mark.parametrize(
    "parte", ["inciso II", "III", "II, b", "b", "“b”", "alínea b", "a", "e", "caput", "a e b"]
)
def test_espaco_a_mais_nao_esconde_o_que_se_emenda_na_norma(parte: str, espaco: str) -> None:
    """Coruja no #255: em "§ 1º,  inciso II", com dois espaços, uma leitura terminava a norma no
    "§ 1º" e a outra, que juntava os espaços antes, engolia o inciso."""
    for molde in (
        "A V15 se fundamenta na {{F3.v1}},{e}{p}.",
        "A V15 se fundamenta na {{F3.v1}}{e}{p}.",
        "A V15 se fundamenta na {{F2.v1}} e na {{F3.v1}},{e}{p}.",
        "Conforme a {{F3.v1}},{e}{p}, a V15 se fundamenta.",
        "A V15 se fundamenta na {p}{e}da{e}{{F3.v1}}.",
    ):
        c = conferir(molde.format(e=espaco, p=parte), V15, [2, 3])
        assert c.problemas, c.texto


@pytest.mark.parametrize("espaco", ESPACOS)
def test_o_espaco_da_frase_e_um_so_para_quem_confere_e_para_quem_le(espaco: str) -> None:
    for texto in (
        "A V15 se fundamenta na {F3.v1}.",
        "A V15 se fundamenta na {F2.v1} e na {F3.v1}.",
        "A V15 trata de rendimentos acima de {F1.v1} no ano.",
        "A V15 se fundamenta na {F3.v1}, inciso II.",
    ):
        certo = conferir(texto, V15, [1, 2, 3])
        c = conferir(texto.replace(" ", espaco) + espaco, V15, [1, 2, 3])
        assert (c.texto, c.problemas) == (certo.texto, certo.problemas)


INVISIVEIS = [
    "\u200b", "\u2060", "\ufeff", "\u00ad", "\u202e", "\x00", "\x08", "\ue000", "\u034f", "\u0336",
]  # fmt: skip


@pytest.mark.parametrize("invisivel", INVISIVEIS)
def test_caractere_que_nao_se_ve_reprova(invisivel: str) -> None:
    """Partida por ele, a palavra continua legível e nenhuma lista a reconhece."""
    for texto in (
        "A V15 se fundamenta em De|creto.",
        "A V15 tem base em M|P.",
        "A V15 trata de rendimentos em do|is documentos.",
        "A V15 trata de rendimentos acima de {F1.v1} mi|l no ano.",
        "A V15 se fundamenta na {F3.v1},| inciso II.",
        "A V15 se fundamenta na {F3.v1}.|",
    ):
        c = conferir(texto.replace("|", invisivel), V15, [1, 2, 3])
        assert c.problemas, c.texto


def test_o_acento_composto_e_o_mesmo_acento() -> None:
    frase = unicodedata.normalize("NFD", "A V15 é fundamentada na {F2.v1} e na {F3.v1}.")
    assert conferir(frase, V15, [2, 3]).problemas == ()


def test_norma_depois_de_um_nome_nao_e_do_nome() -> None:
    fatos = [_fato("Fundamenta V15, “Rendimentos altos”: Lei nº 9.250/1995, art. 16-A.")]
    assert conferir("A V15 se fundamenta na {F1.v1}.", fatos, [1]).problemas == ()


def test_a_alinea_do_fato_fica_inteira_no_marcador() -> None:
    fatos = _base("Lei nº 9.250/1995, art. 8º, II, a")
    c = conferir("A V15 se fundamenta na {F2.v1} e na {F2.v2}.", fatos)
    assert c.problemas == ()
    assert "art. 8º, II, a e na Lei nº 9.250, de" in c.texto


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        # sem o número, a espécie tem de ser a do fato
        ("A V15 tem base em lei.", True),
        ("A V15 tem base em artigo de lei.", True),
        ("A V15 tem base em decreto.", False),
        ("A V15 tem base em medida provisória.", False),
        ("A V15 tem base em uma IN.", False),
        ("A V15 tem base na Constituição.", False),
        ("A V15 tem base em inciso de lei.", False),
        # palavra comum não é espécie
        ("A V15 tem base na legislação, em um dispositivo aprovado.", True),
        ("A V15 trata da resolução de pendências.", True),
    ],
)
def test_especie_sem_numero_e_a_do_fato(texto: str, passa: bool) -> None:
    c = conferir(texto)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


def test_a_especie_e_a_do_fato_apontado_e_nao_a_de_outro() -> None:
    assert conferir("A V15 tem base em lei.", apontados=[2]).problemas == ()
    assert conferir("A V15 tem base em lei.", apontados=[1]).problemas != ()


def test_especie_solta_no_fato_nao_vai_para_a_norma_dele() -> None:
    fatos = [_fato("Fundamenta V15: Lei nº 9.250/1995, art. 16-A, a regulamentar por decreto.")]
    assert conferir("A V15 se fundamenta no decreto ({F1.v1}).", fatos, [1]).problemas != ()
    assert conferir("A V15 se fundamenta na {F1.v1}.", fatos, [1]).problemas == ()


def test_quem_editou_a_norma_tambem_so_sai_no_marcador() -> None:
    fatos = _base("Instrução Normativa RFB nº 81/2001, art. 10")
    assert conferir("A V15 se fundamenta na {F2.v1}.", fatos).problemas == ()
    assert conferir("A V15 se fundamenta na RFB, na {F2.v1}.", fatos).problemas != ()


@pytest.mark.parametrize(
    "pedaco", [", III", " (h)", ", com a redação anterior", ", redação anterior"]
)
def test_pedaco_de_uma_citacao_do_fato_nao_vai_para_a_outra(pedaco: str) -> None:
    fatos = _base("Lei nº 9.250/1995, art. 4º, III, h (redação anterior)")
    c = conferir(f"A V15 se fundamenta na {{F2.v2}}{pedaco}.", fatos)
    assert c.problemas, c.texto


@pytest.mark.parametrize("parte", ["(II)", "(ii)", "nº", "Nº"])
def test_parte_solta_no_fato_nao_vai_para_a_norma_dele(parte: str) -> None:
    fatos = [
        *_base("Lei nº 9.250/1995, art. 16-A"),
        _fato("Fundamenta V15: art. 132, inciso II, do Regulamento, no ano."),
    ]
    assert conferir("A V15 se fundamenta na {F2.v1} no ano.", fatos, [2, 3]).problemas == ()
    c = conferir(f"A V15 se fundamenta na {{F2.v1}} {parte}", fatos, [2, 3])
    assert c.problemas, c.texto


def test_a_redacao_anterior_nao_some_da_citacao() -> None:
    """Sem "(redação anterior)", a frase citaria o texto vigente, que é outro."""
    c = conferir(
        "A V15 se fundamenta na {F2.v1}.",
        _base("Lei nº 9.250/1995, art. 8º, II, b (redação anterior)"),
    )
    assert c.texto == "A V15 se fundamenta na Lei nº 9.250/1995, art. 8º, II, b (redação anterior)."
    assert c.problemas == ()


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        # o par que o fato diz: art. 6º-A do Convênio, e não da Lei
        ("A V15 se apoia no art. {F2.v1}, § {F2.v2}, do Convênio ICMS nº {F2.v3}.", True),
        ("A V15 se apoia no artigo {F2.v1} do Convênio ICMS nº {F2.v3}.", True),
        ("A V15 se apoia no parágrafo {F2.v2} do Convênio ICMS nº {F2.v3}.", True),
        ("A V15 se apoia no art. {F2.v1} da {F2.v4}.", False),
        ("A V15 se apoia no § {F2.v1} do Convênio ICMS nº {F2.v3}.", False),
        ("A V15 se apoia no art. {F2.v2} do Convênio ICMS nº {F2.v3}.", False),
        # e o número do parágrafo não vira posição
        ("A V15 aparece em {F2.v2} lugar.", False),
        # o ato que a gramática não conhece vem com a palavra do fato antes do "nº"
        ("A V15 se apoia na Convenção nº {F2.v3}.", False),
        ("A V15 se apoia no Ajuste SINIEF nº {F2.v3}.", False),
        ("A V15 se apoia no nº {F2.v3}.", False),
        # e nunca com uma espécie escrita pelo modelo
        ("A V15 se apoia no Decreto, art. {F2.v1}.", False),
        ("A V15 se apoia na Lei, em convênio ICMS nº {F2.v3}.", False),
    ],
)
def test_citacao_fora_da_gramatica_vai_com_os_rotulos_do_fato(texto: str, passa: bool) -> None:
    solta = _base("art. 6º-A, § 3º, do Convênio ICMS nº 12/2020")
    lei = "Lei nº 9.250, de 26/12/1995"
    assert valores_do_fato(solta[1].texto) == ["6º-A", "3º", "12/2020", lei]
    c = conferir(texto, solta)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        # duas bases da mesma verificação, cada uma do seu fato
        ("A V15 é fundamentada na {F2.v1} e na {F3.v1}.", True),
        ("A V15 trata de rendimentos acima de {F1.v1} e se fundamenta na {F2.v1}.", True),
        ("A V15 é fundamentada na {F2.v1} e na {F4.v1}.", True),
        # o código tem de estar nos fatos de todas elas
        ("A V14 é fundamentada na {F2.v1}.", False),
        ("A V14 e a V15 são fundamentadas na {F2.v1} e na {F4.v1}.", False),
        ("No grupo G1, a V15 é fundamentada na {F2.v1} e na {F4.v1}.", False),
        ("No grupo G1, a V15 é fundamentada na {F4.v1}.", True),
        # número continua de um fato só
        ("A V15 trata de {F1.v1} e de {F5.v1}, na {F2.v1}.", False),
        ("A verificação trata de {F1.v1} e de {F5.v1}, na {F2.v1}.", False),
        ("A verificação trata de {F1.v1} e se fundamenta na {F2.v1} e na {F3.v1}.", True),
    ],
)
def test_normas_de_fatos_diferentes_do_mesmo_codigo(texto: str, passa: bool) -> None:
    fatos = [
        *_base("Lei nº 9.250/1995, art. 16-A"),
        _fato("Fundamenta V15: Lei nº 9.250/1995, art. 16-A, § 1º, dispositivo."),
        _fato("Fundamenta V15 e V14, do grupo G1: Lei nº 9.250/1995, art. 6º-A, dispositivo."),
        _fato("V15 pede documento acima de R$ 700 mil."),
    ]
    c = conferir(texto, fatos, [1])
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


# Resposta com vários donos: o trecho do número é lido inteiro por listas positivas (#209).
SECOES = [
    _fato("A declaração tem 14 seções."),
    _fato(
        "Seção 7, “Aplicações financeiras no exterior (Lei nº 14.754/2023)”: subsidiada por 2 tipos"
        " de documento."
    ),
    _fato("Seção 9, “Pagamentos efetuados”: subsidiada por 5 tipos de documento."),
]
BASES = [
    _fato("V14 é fundamentada pela Lei nº 9.250/1995, art. 6º-A, § 3º."),
    _fato("V15 é fundamentada pela Lei nº 9.250/1995, art. 16-A."),
]


@pytest.mark.parametrize(
    ("texto", "apontados", "fatos", "passa"),
    [
        (
            "A seção {F2.v1}, “Aplicações financeiras no exterior ({F2.v2})”, é subsidiada por"
            " {F2.v3} tipos de documento.",
            [2],
            SECOES,
            True,
        ),
        ("A seção {F3.v1}, “Pagamentos efetuados ({F2.v2})”, aparece.", [2, 3], SECOES, False),
        (
            "A seção {F2.v1}, “Aplicações financeiras no exterior (Lei {F2.v2})”.",
            [2],
            SECOES,
            False,
        ),
        (
            "A V14 é fundamentada pela {F1.v1}; a V15 é fundamentada pela {F2.v1}.",
            [1, 2],
            BASES,
            True,
        ),
        ("A V14 é fundamentada pela {F1.v1}; a V15 também.", [1, 2], BASES, False),
        ("A V15 é fundamentada pela {F1.v1}.", [1, 2], BASES, False),
        ("Pela {F2.v1}, a V15 é fundamentada.", [1, 2], BASES, True),
        ("A V14 aparece; assim como a V15, é fundamentada pela {F2.v1}.", [1, 2], BASES, False),
    ],
)
def test_a_norma_de_um_dono_nao_vai_para_outro(
    texto: str, apontados: list[int], fatos: list[ClaimOut], passa: bool
) -> None:
    c = conferir(texto, fatos, apontados)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("A seção {F2.v1}, “Aplicações financeiras no exterior ({F2.v2})”, aparece.", True),
        ("A seção {F2.v1}, aplicações financeiras no exterior ({F2.v2}), aparece.", True),
        # a seção 7 é da declaração, e não da lei
        ("A seção {F2.v1} da {F2.v2} é subsidiada por {F2.v3} tipos de documento.", False),
        ("A seção {F2.v1} é da {F2.v2}.", False),
        ("A {F2.v2} aparece na seção {F2.v1}.", False),
        ("A seção {F2.v1} é subsidiada por {F2.v3} tipos de documento da {F2.v2}.", False),
        ("A seção {F2.v1} é subsidiada por {F2.v3} tipos de documento ({F2.v2}).", False),
    ],
)
def test_a_norma_do_nome_da_secao_so_sai_dentro_dele(texto: str, passa: bool) -> None:
    c = conferir(texto, SECOES, [2])
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


def test_gerativo_a_citacao_da_frase_e_sempre_uma_do_fato() -> None:
    """Todo par (citação do fato, o que o modelo escreve em volta): ou a frase sai, ou as citações
    e as espécies do texto final são exatamente as do fato."""
    antes = ["na ", "a ", "(", "no Decreto ", "na IN RFB nº ", "na MP ", "no art. ", "no caput da ",
             "no § ", "no inciso I da ", "conforme "]  # fmt: skip
    depois = [".", ", dispositivo.", ", II.", ", § único.", ", caput.", " (redação anterior).", "-B.",
              ", um decreto.", ", e não uma portaria.", ", a base da V15.", " e seguintes.", ")."]  # fmt: skip
    aceitas = 0
    for citacao in (LEI, *NO_TEXTO):
        fatos = _base(citacao)
        for v, a, d in ((v, a, d) for v in (1, 2) for a in antes for d in depois):
            c = conferir(f"A V15 se fundamenta {a}{{F2.v{v}}}{d}", fatos)
            if c.problemas:
                continue
            aceitas += 1
            do_texto = [m.group(0) for m in re.finditer(NORMA, c.texto)]
            assert do_texto == [valores_do_fato(fatos[1].texto)[v - 1]], c.texto
            sem_a_citacao = c.texto.replace(do_texto[0], " ")
            assert not palavras_legais(sem_a_citacao), c.texto
    assert aceitas >= 2 * len(NO_TEXTO)  # o caminho que aceita também é exercitado
