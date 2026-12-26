"""Pseudonimização que grava o texto como veio (#253): a detecção de CPF é sobre a forma
normalizada (NFKC e dígitos em ASCII), numa CÓPIA com mapa para o original, e a troca é feita no
original. "1º", "nº", "§ 1º" e "m²" ficam; nenhum CPF que a forma normalizada revela escapa.
"""

import json
import re
import unicodedata
from pathlib import Path

import pytest
import yaml
from pydantic import SecretStr

from irpf_ai.core.security import (
    _ascii,
    contem_cpf,
    cpf_valido,
    pseudonimizar_cpf,
    pseudonimizar_normalizando,
    pseudonimizar_preservando,
    pseudonimizar_texto,
    trechos_de_cpf_da_conversa,
)

CHAVE = SecretStr("chave-de-teste-com-32-caracteres-ou-mais")
CPF = "529.982.247-25"
TOKEN = f"<cpf:{pseudonimizar_cpf(CPF, CHAVE)}>"


def _largura_total(texto: str) -> str:
    """O mesmo texto ASCII em largura total (U+FF01 em diante)."""
    return "".join(chr(ord(c) + 0xFEE0) for c in texto)


LARGURA_TOTAL = _largura_total(CPF)
SOBRESCRITO = "\u2075\u00b2\u2079.\u2079\u2078\u00b2.\u00b2\u2074\u2077-\u00b2\u2075"


@pytest.mark.parametrize(
    "texto",
    [
        "Lei nº 9.250/1995, art. 16-A, § 1º",
        "1º: SINT-CT-006 (Zilda Zanetti); 2º: SINT-CT-001; 3ª fonte",
        "Área de 120 m², ½ do imóvel, a ﬁcha e o nº 42.",
        "Sem dígito nenhum: nº, º, ª e ﬁ.",
    ],
)
def test_texto_sem_cpf_fica_como_veio(texto: str) -> None:
    assert pseudonimizar_preservando(texto, CHAVE) == texto


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        (f"Titular nº 1, CPF {CPF} (1º).", f"Titular nº 1, CPF {TOKEN} (1º)."),
        (f"CPF {LARGURA_TOTAL} no § 1º.", f"CPF {TOKEN} no § 1º."),
        (f"CPF {SOBRESCRITO}, art. 2º.", f"CPF {TOKEN}, art. 2º."),
        (f"DOC{CPF}nº", f"DOC{TOKEN}nº"),
        (f"1º {CPF} e 2º {LARGURA_TOTAL}", f"1º {TOKEN} e 2º {TOKEN}"),
    ],
)
def test_cpf_trocado_no_original_e_o_resto_fica(texto: str, esperado: str) -> None:
    assert pseudonimizar_preservando(texto, CHAVE) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        f"Para {CPF}: existe 1 tipo de ativo.",
        "DEADBEEF52998224725",
        "a" + CPF + "b" * 52,
        f"<cpf:{'7b3e' * 16}> e {CPF}",
    ],
)
def test_texto_ascii_sai_igual_ao_de_antes(texto: str) -> None:
    assert pseudonimizar_preservando(texto, CHAVE) == pseudonimizar_texto(texto, CHAVE)


def _corpus() -> list[str]:
    casos = json.loads(Path("web/src/test/retrato-publico.casos.json").read_text(encoding="utf-8"))[
        "casos"
    ]
    roteiro = json.loads(Path("evals/respostas/demo.json").read_text(encoding="utf-8"))
    extras = [
        f"Lei nº 9.250, § 1º, CPF {LARGURA_TOTAL}.",
        f"1º{SOBRESCRITO}º",
        f"nº{CPF}nº",
        f"½{CPF}",
        f"{CPF}½",
        f"CPF {_largura_total('52998224725')} e {CPF}",
    ]
    return (
        [c["markdown"] for c in casos]
        + [r["answer"] for r in roteiro["respostas"].values()]
        + extras
    )


_TOKEN = re.compile(r"(<cpf:[0-9a-f]{64}>)")


def _so_cpfs_novos(antigo: str, novo: str) -> list[str]:
    """Confere que `novo` é `antigo` com mais CPFs trocados, e nada mais: cada pedaço de
    `novo` fora dos tokens novos está em `antigo`, na ordem, e cada token novo cobre em `antigo`
    um trecho cujos 11 algarismos são o CPF desse token. Devolve os trechos trocados."""
    velhos = set(_TOKEN.findall(antigo))
    partes = _TOKEN.split(novo)
    molde = "".join(
        re.escape(p) if i % 2 == 0 or p in velhos else "(.+?)" for i, p in enumerate(partes)
    )
    casado = re.fullmatch(molde, antigo, re.DOTALL)
    assert casado is not None, "o texto fora dos CPFs novos mudou"
    novos = [p for i, p in enumerate(partes) if i % 2 and p not in velhos]
    for trecho, token in zip(casado.groups(), novos, strict=True):
        digitos = "".join(c for c in trecho if c.isdigit())
        assert len(digitos) == 11
        assert token == f"<cpf:{pseudonimizar_cpf(digitos, CHAVE)}>"
    return list(casado.groups())


@pytest.mark.parametrize("texto", _corpus())
def test_normalizar_a_saida_nova_da_a_entrada_do_agente(texto: str) -> None:
    """A forma normalizada do texto gravado é a entrada do agente (`pseudonimizar_normalizando`),
    e esta é a de antes com mais CPFs trocados (a passada flexível do #254), e nada mais: nenhum
    token antigo some, e fora dos CPFs novos nada muda."""
    novo = pseudonimizar_preservando(texto, CHAVE)
    agente = pseudonimizar_normalizando(texto, CHAVE)
    antigo = pseudonimizar_texto(texto, CHAVE)

    assert _ascii(novo) == agente
    trocados = _so_cpfs_novos(antigo, agente)
    if not trocados:
        assert agente == antigo  # byte a byte igual quando a passada flexível não acha nada
    assert not contem_cpf(novo)


# ------------ revisão do Lince no PR #257: a troca que atravessa um caractere expandido

P = "2" + "0" * 7 + "531"  # CPF válido sintético que termina em 1 e começa com 2
TOKEN_P = f"<cpf:{pseudonimizar_cpf(P, CHAVE)}>"
MEIO = P[:-1] + "½" + P[1:]  # NFKC de "½": 1, barra de fração, 2 (fecha um CPF e abre outro)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        (f"§ 1º DOC{MEIO} nº", f"§ 1º DOC{TOKEN_P}\u2044{TOKEN_P} nº"),
        (f"§ 1º {MEIO}DE nº", f"§ 1º {TOKEN_P}\u2044{TOKEN_P}DE nº"),
        (f"§ 1º {MEIO} nº", f"§ 1º {TOKEN_P}\u2044{TOKEN_P} nº"),  # o controle sem letras
    ],
)
def test_troca_que_atravessa_caractere_expandido_deixa_os_dois_tokens(
    texto: str, esperado: str
) -> None:
    novo = pseudonimizar_preservando(texto, CHAVE)

    assert novo == esperado
    assert _ascii(novo) == pseudonimizar_texto(texto, CHAVE)


def _cpf_com(primeiro: str, ultimo: str) -> str:
    """Um CPF válido sintético que começa e termina pelos algarismos dados."""
    for base in range(10**7, 10**8):
        candidato = f"{primeiro}{base:08d}"
        soma = sum(int(d) * (10 - i) for i, d in enumerate(candidato))
        dv1 = (soma * 10 % 11) % 10
        soma = sum(int(d) * (11 - i) for i, d in enumerate(candidato + str(dv1)))
        dv2 = (soma * 10 % 11) % 10
        if str(dv2) == ultimo and len(set(candidato)) > 1:
            return f"{candidato}{dv1}{dv2}"
    raise AssertionError


FRACOES = {"½": ("1", "2"), "⅓": ("1", "3"), "¼": ("1", "4"), "¾": ("3", "4"),
           "⅔": ("2", "3"), "⅛": ("1", "8"), "⅝": ("5", "8"), "⅞": ("7", "8")}  # fmt: skip
PONTAS = [("", ""), ("DOC", ""), ("", "DE"), ("DOC", "DE"), ("1º ", " nº"), ("nº", "º")]


@pytest.mark.parametrize("pontas", PONTAS)
@pytest.mark.parametrize("fracao", FRACOES)
def test_fracao_entre_dois_cpfs_nas_pontas(fracao: str, pontas: tuple[str, str]) -> None:
    numerador, denominador = FRACOES[fracao]
    primeiro, segundo = _cpf_com("2", numerador), _cpf_com(denominador, "5")
    texto = f"§ 1º {pontas[0]}{primeiro[:-1]}{fracao}{segundo[1:]}{pontas[1]} fim"

    novo = pseudonimizar_preservando(texto, CHAVE)

    assert _ascii(novo) == pseudonimizar_texto(texto, CHAVE)
    sem_tokens = re.sub(r"<cpf:[0-9a-f]{64}>", "", novo)
    assert "cpf:" not in sem_tokens.lower(), novo
    assert novo.startswith("§ 1º ")
    assert novo.endswith(" fim")


def test_acento_decomposto_na_fronteira_do_hash() -> None:
    """Sugestão do Lince: a letra com a marca combinante é uma unidade, como no NFKC da cadeia
    inteira ("o" + til é "õ"): a fronteira do hash protegido é a mesma das duas formas."""
    texto = "§ 1º " + P + "a" * 21 + "o\u0303"

    assert _ascii(pseudonimizar_preservando(texto, CHAVE)) == pseudonimizar_texto(texto, CHAVE)


# ------------ #254: a passada flexível do chat (decisão do Maestro na #254)


def _com_dv(base: str) -> str:
    """Os 9 algarismos com os 2 DVs de CPF (para montar exemplo com DV válido de propósito)."""

    def digito(parcial: str) -> str:
        resto = sum(int(d) * (len(parcial) + 1 - i) for i, d in enumerate(parcial)) % 11
        return "0" if resto < 2 else str(11 - resto)

    primeiro = digito(base)
    return base + primeiro + digito(base + primeiro)


_CELULAR = _com_dv("119876543")  # 11 algarismos com DV de CPF válido, escritos como celular
CELULAR = f"({_CELULAR[:2]}) {_CELULAR[2:7]}-{_CELULAR[7:]}"


@pytest.mark.parametrize(
    "escrita",
    [
        "529.982.247\u201325",  # meia-risca
        "529.982.247\u201425",  # travessão
        "529.982.247\u201125",  # hífen não separável
        "529.982.247\u201025",  # hífen U+2010
        "529\u00b7982\u00b7247-25",  # ponto médio
        "529.982.247\u221225",  # sinal de menos
        "529\u200b982\u200b247\u200b25",  # invisíveis entre os grupos
        "529\u00ad982\u00ad247\u00ad25",  # hífen suave
        "529982247\u201425",  # 9-2 (acréscimo do Maestro)
        "529 . 982 . 247 . 25",  # 3 separadores, com brancos
        "529.\n982.\n247-\n25",  # quebra de linha
        "529 \u2014 982 \u2014 247 \u2014 25",
        "529_982_247_25",
        "529:982:247:25",
        "529 / 982 / 247 / 25",
        "52\u2490982247\u201425",  # "⒐" é 9 e ponto: o 9-2 com o ponto que o caractere traz
        "\u2075\u00b2\u2079\u00b7\u2079\u2078\u00b2\u00b7\u00b2\u2074\u2077\u2014\u00b2\u2075",
    ],
)
def test_passada_flexivel_troca_o_cpf_com_separador_incomum(escrita: str) -> None:
    texto = f"O CPF {escrita} consta."

    assert pseudonimizar_preservando(texto, CHAVE) == f"O CPF {TOKEN} consta."
    assert TOKEN in pseudonimizar_normalizando(texto, CHAVE)
    assert not contem_cpf(pseudonimizar_normalizando(texto, CHAVE))


@pytest.mark.parametrize(
    ("texto", "gravado"),
    [
        ("85 m\u00b2529.982.247-25 fim", f"85 m\u00b2{TOKEN} fim"),  # sobrescrito antes
        ("CPF 52998224725\u00b9 fim", f"CPF {TOKEN}\u00b9 fim"),  # e depois
        ("1\u00ba529\u00b7982\u00b7247\u201425\u00aa", f"1\u00ba{TOKEN}\u00aa"),
        ("\u33a1529.982.247-25", f"\u33a1{TOKEN}"),  # o "2" de ㎡ não emenda
        (
            f"85 m\u00b2{SOBRESCRITO}\u00ba",
            f"85 m\u00b2{TOKEN}\u00ba",
        ),  # sobrescrito com sobrescrito
        (f"1{SOBRESCRITO}", f"1{TOKEN}"),  # o algarismo não decimal nunca emenda
        ("DOC529982247\u201425DE", f"DOC{TOKEN}DE"),  # colado a letra
        (f"{TOKEN}529.982.247\u201425", f"{TOKEN}{TOKEN}"),  # o token de antes fica
    ],
)
def test_passada_flexivel_com_vizinho_colado(texto: str, gravado: str) -> None:
    assert pseudonimizar_preservando(texto, CHAVE) == gravado


@pytest.mark.parametrize(
    "texto",
    [
        "529....982.247-25",  # 4 separadores
        "52998 224725",  # outro agrupamento: limite conhecido (ADR 0013)
        "5 2 9 9 8 2 2 4 7 2 5",
        "529.982.247\u201426",  # DV errado
        "5299822472512",  # algarismos demais
        "1529982247\u201425",  # o algarismo antes emenda
        "529,982,247-25",  # vírgula corta
        "529a982b247c25",  # letra corta
        "R$ 1.234.567,89",
        "NIRE 353.0000000-0",  # DV de CPF válido, de propósito (aceite da #254)
        f"Ligue {CELULAR} amanhã",  # DV de CPF válido, de propósito (aceite da #254)
    ],
)
def test_passada_flexivel_nao_toca_no_que_nao_e_cpf(texto: str) -> None:
    assert cpf_valido(_CELULAR)
    assert cpf_valido("35300000000")
    assert pseudonimizar_preservando(texto, CHAVE) == texto
    assert pseudonimizar_normalizando(texto, CHAVE) == pseudonimizar_texto(texto, CHAVE)


@pytest.mark.parametrize(
    "texto",
    ["O CPF 529.982.247\u201425 consta.", "85 m\u00b2529.982.247-25", f"Ligue {CELULAR}"],
)
def test_passada_flexivel_e_idempotente(texto: str) -> None:
    uma = pseudonimizar_preservando(texto, CHAVE)
    assert pseudonimizar_preservando(uma, CHAVE) == uma
    assert pseudonimizar_normalizando(uma, CHAVE) == _ascii(uma)


def _perguntas_do_golden() -> list[str]:
    golden = yaml.safe_load(Path("evals/golden/demo.yaml").read_text(encoding="utf-8"))
    return [caso["pergunta"] for caso in golden["casos"]]


def test_entrada_do_agente_byte_a_byte_igual_no_golden_e_nas_fixtures() -> None:
    """Decisão do Maestro na #254 (pedida pela #265): sempre que a passada flexível não acha
    nada, a entrada do agente é exatamente a de antes. Nas 50 perguntas do golden ela não acha
    nada; nas 174 fixtures do retrato e nas respostas do roteiro, só muda onde troca um CPF."""
    perguntas = _perguntas_do_golden()
    assert len(perguntas) == 50
    for pergunta in perguntas:
        assert pseudonimizar_normalizando(pergunta, CHAVE) == pseudonimizar_texto(pergunta, CHAVE)
    mudaram = 0
    for texto in _corpus():
        antes, agora = pseudonimizar_texto(texto, CHAVE), pseudonimizar_normalizando(texto, CHAVE)
        if agora != antes:
            mudaram += 1
            assert _so_cpfs_novos(antes, agora)  # só CPFs a mais, nada fora deles
    assert mudaram > 0  # as fixtures do retrato têm CPF de separador incomum, de propósito


# ------------ revisão adversarial do PR da #254: agrupamentos, invisíveis, ponto fixo


@pytest.mark.parametrize(
    "texto",
    [
        f"Protocolo {_com_dv('529982247')[:6]} / {_com_dv('529982247')[6:]}",  # 6-5 com " / "
        f"| {_com_dv('380548673')[:6]} | {_com_dv('380548673')[6:]} |",  # tabela 6|5
        "529 \u2013 98224725",  # 3-8 com meia-risca
        "529982 \u2013 247 \u2013 25",  # 6-3-2 com meia-risca
        "529 \u2013 982247 \u2013 25",  # 3-6-2
        "529 \u2013 982 \u2013 24725",  # 3-3-5
        "529982\u201424725",  # 6-5 com travessão
    ],
)
def test_agrupamento_fora_da_decisao_com_separador_incomum_fica(texto: str) -> None:
    """Decisão do Maestro na #254: só o 3-3-3-2, o 9-2 e os 11 seguidos com separador incomum
    (o resto é limite conhecido). O número que não é CPF não muda, mesmo com DV válido."""
    assert pseudonimizar_preservando(texto, CHAVE) == texto


@pytest.mark.parametrize(
    "texto",
    [
        "529982\u200b24725",  # o invisível é tirado: 11 seguidos
        "529\u200b982.247-25",  # a regra de sempre através do invisível (6-3-2 com ". -")
        "529982.247-25",  # a regra de sempre, sem invisível
        "529     .982.247-25",  # brancos seguidos contam como um: 2 no intervalo
        "529 \u200b.\u200b \u200b982.247-25",  # os invisíveis não contam no limite de 3
        "529 \u200b \u200b.982.247-25",  # o invisível não quebra a sequência de brancos
    ],
)
def test_invisiveis_tirados_e_brancos_seguidos(texto: str) -> None:
    assert pseudonimizar_preservando(texto, CHAVE) == TOKEN


def test_troca_que_solta_o_vizinho_chega_ao_ponto_fixo() -> None:
    """Revisão adversarial: a troca flexível de um CPF solta o vizinho para a regra de sempre; as
    passadas se repetem até nenhuma achar nada, e a forma gravada é idempotente."""
    vizinho = _com_dv("584653085")
    texto = f"Veja 1\u200b{vizinho[:-1]}\u2070529.982.247-25 fim"  # o último algarismo é "⁰"

    gravada = pseudonimizar_preservando(texto, CHAVE)

    assert gravada.count("<cpf:") == 2
    assert pseudonimizar_preservando(gravada, CHAVE) == gravada
    assert not contem_cpf(gravada)
    assert not contem_cpf(pseudonimizar_normalizando(texto, CHAVE))


def test_unidade_cortada_continua_nao_decimal() -> None:
    """A fração que fecha um CPF e encosta no outro ("½" é 1, barra de fração e 2): o "2" veio de
    um caractere não decimal e não emenda, mesmo depois que o original é reescrito."""
    outro = _com_dv("820313923")
    texto = f"Veja {outro[:-1]}\u00bd529\u2014982\u2014247\u201425 fim"

    gravada = pseudonimizar_preservando(texto, CHAVE)

    assert gravada.count("<cpf:") == 2
    assert not contem_cpf(gravada)


@pytest.mark.parametrize("texto", _corpus())
def test_corpus_idempotente_e_sem_cpf(texto: str) -> None:
    gravada = pseudonimizar_preservando(texto, CHAVE)
    assert pseudonimizar_preservando(gravada, CHAVE) == gravada
    assert not contem_cpf(gravada)
    assert not contem_cpf(pseudonimizar_normalizando(texto, CHAVE))


# ------------ revisão do Lince no PR #288 (decisão do Maestro sobre a unidade de área)

_SOBRESCRITOS = dict(
    zip("0123456789", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079", strict=True)
)


@pytest.mark.parametrize(
    "intervalo",
    ["  ", "\r\n", "\t\t", "\u00a0\u00a0", " \u200b "],
    ids=["dois_espacos", "crlf", "duas_tabulacoes", "dois_nbsp", "espaco_zwsp_espaco"],
)
@pytest.mark.parametrize("posicao", [3, 6], ids=["primeiro", "segundo"])
def test_brancos_repetidos_contam_como_um_nos_dois_primeiros_intervalos(
    intervalo: str, posicao: int
) -> None:
    """A forma visível do intervalo é colapsada como a contagem: os brancos seguidos são um
    espaço da regra de sempre, e o último intervalo pode ter o separador incomum."""
    d = "52998224725"
    texto = d[:posicao] + intervalo + d[posicao:9] + "\u2014" + d[9:]

    assert pseudonimizar_preservando(texto, CHAVE) == TOKEN
    assert TOKEN in pseudonimizar_normalizando(texto, CHAVE)


@pytest.mark.parametrize("unidade", ["m\u00b2", "\u33a1"], ids=["m2", "m2_numa_letra"])
@pytest.mark.parametrize("todo_sobrescrito", [False, True], ids=["ultimo", "todos"])
def test_unidade_de_area_fica_quando_o_cpf_seguinte_tambem_e_valido(
    unidade: str, todo_sobrescrito: bool
) -> None:
    """Duas janelas com DV válido: a que começa no "2" da unidade e a do CPF. Fica a do CPF, e a
    unidade é preservada (decisão do Maestro no PR #288)."""
    n = _com_dv("100000004")
    assert cpf_valido("2" + n[:-1])  # a outra janela também tem DV válido, de propósito
    escrito = (
        "".join(_SOBRESCRITOS[c] for c in n) if todo_sobrescrito else n[:-1] + _SOBRESCRITOS[n[-1]]
    )
    token = f"<cpf:{pseudonimizar_cpf(n, CHAVE)}>"

    gravada = pseudonimizar_preservando(f"85 {unidade}{escrito} fim", CHAVE)

    assert gravada == f"85 {unidade}{token} fim"
    assert token in pseudonimizar_normalizando(f"85 {unidade}{escrito} fim", CHAVE)


@pytest.mark.parametrize("marca", ["\u0338", "\u0301", "\u20e3"])
def test_marca_depois_do_ultimo_algarismo_entra_na_troca(marca: str) -> None:
    """Solta depois do token, a marca seria composta com o ">" pela NFKC ("≯"), e o agente, o
    Redis, o titulador e a busca receberiam o token sem fecho."""
    texto = "529982247\u201425" + marca + " fim"

    gravada = pseudonimizar_preservando(texto, CHAVE)
    agente = pseudonimizar_normalizando(texto, CHAVE)

    assert gravada == f"{TOKEN} fim"
    assert agente == f"{TOKEN} fim"
    assert re.fullmatch(r"<cpf:[0-9a-f]{64}> fim", unicodedata.normalize("NFKC", gravada))


# ------------ rodada 2 do Lince no PR #288: a passada de sempre e a unidade de área

_INVISIVEIS_DA_SONDA = ("\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad", "\u0301")


@pytest.mark.parametrize("unidade", ["m\u00b2", "\u33a1"], ids=["m2", "m2_numa_letra"])
@pytest.mark.parametrize("corte", range(1, 11))
def test_unidade_de_area_com_invisivel_entre_os_algarismos(unidade: str, corte: int) -> None:
    """Com o invisível antes do último algarismo, a passada de sempre, que para nele, acharia "2"
    + 10 algarismos (DV válido) e levaria o quadrado da unidade. Nos dez cortes: o token exato, a
    unidade intacta, a posição inicial no original, o token que a busca pelos 11 algarismos
    produz e a entrada do agente, que não volta à escolha de sempre."""
    n = _com_dv("100000004")
    texto = f"85 {unidade}{n[:corte]}\u200b{n[corte:]} fim"
    token = f"<cpf:{pseudonimizar_cpf(n, CHAVE)}>"
    outro = f"<cpf:{pseudonimizar_cpf('2' + n[:-1], CHAVE)}>"

    agente = pseudonimizar_normalizando(texto, CHAVE)

    assert pseudonimizar_preservando(texto, CHAVE) == f"85 {unidade}{token} fim"
    assert trechos_de_cpf_da_conversa(texto) == [(3 + len(unidade), len(texto) - len(" fim"))]
    assert pseudonimizar_preservando(n, CHAVE) == token  # o termo da busca dá o mesmo token
    assert token in agente
    assert outro not in agente


def test_sonda_da_unidade_de_area_nas_escritas_e_invisiveis() -> None:
    """A sonda do Lince, ampliada: duas unidades, quatro escritas dos algarismos, sete invisíveis
    (seis de formato e uma marca combinante) e os dez cortes internos."""
    n = _com_dv("100000004")
    token = f"<cpf:{pseudonimizar_cpf(n, CHAVE)}>"
    escritas = {
        "ascii": n,
        "largura_total": "".join(chr(0xFF10 + int(c)) for c in n),
        "ultimo_sobrescrito": n[:-1] + _SOBRESCRITOS[n[-1]],
        "todos_sobrescritos": "".join(_SOBRESCRITOS[c] for c in n),
    }
    falhas = []
    for unidade in ("m\u00b2", "\u33a1"):
        for nome, escrito in escritas.items():
            for invisivel in _INVISIVEIS_DA_SONDA:
                for corte in range(1, 11):
                    texto = f"85 {unidade}{escrito[:corte]}{invisivel}{escrito[corte:]} fim"
                    if pseudonimizar_preservando(texto, CHAVE) != f"85 {unidade}{token} fim":
                        falhas.append((unidade, nome, f"U+{ord(invisivel):04X}", corte))

    assert falhas == []


@pytest.mark.parametrize("invisivel", ["\u200b", "\ufeff", "\u0301"])
def test_nota_sobrescrita_fica_quando_o_cpf_anterior_tambem_e_valido(invisivel: str) -> None:
    """O espelho: o "²" de nota logo depois do CPF, com um invisível depois do 1º algarismo. A
    passada de sempre acharia os 10 últimos algarismos e o "2" da nota (DV válido)."""
    m = _com_dv("100000001")
    assert cpf_valido(m[1:] + "2")  # a outra janela também tem DV válido, de propósito
    texto = f"Ref. {m[:1]}{invisivel}{m[1:]}\u00b2 fim"
    token = f"<cpf:{pseudonimizar_cpf(m, CHAVE)}>"

    assert pseudonimizar_preservando(texto, CHAVE) == f"Ref. {token}\u00b2 fim"
    assert trechos_de_cpf_da_conversa(texto) == [(5, 17)]
    assert token in pseudonimizar_normalizando(texto, CHAVE)


def test_marca_depois_de_cpf_comum_fica_na_entrada_do_agente_como_antes() -> None:
    """Sugestão do Lince na rodada 2: com os 11 algarismos comuns, só a passada de sempre atua. A
    gravação absorve a marca, e a entrada do agente fica byte a byte a de antes (decisão do
    Maestro na #254): o token e a marca, que uma NFKC posterior faria "≯"."""
    texto = "52998224725\u0338 fim"

    assert pseudonimizar_preservando(texto, CHAVE) == f"{TOKEN} fim"
    assert pseudonimizar_normalizando(texto, CHAVE) == pseudonimizar_texto(texto, CHAVE)
    assert pseudonimizar_normalizando(texto, CHAVE) == f"{TOKEN}\u0338 fim"
