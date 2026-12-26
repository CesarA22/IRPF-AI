"""Pseudonimização que grava o texto como veio (#253): a detecção de CPF é sobre a forma
normalizada (NFKC e dígitos em ASCII), numa CÓPIA com mapa para o original, e a troca é feita no
original. "1º", "nº", "§ 1º" e "m²" ficam; nenhum CPF que a forma normalizada revela escapa.
"""

import json
import re
from pathlib import Path

import pytest
from pydantic import SecretStr

from irpf_ai.core.security import (
    _ascii,
    contem_cpf,
    pseudonimizar_cpf,
    pseudonimizar_preservando,
    pseudonimizar_texto,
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


@pytest.mark.parametrize("texto", _corpus())
def test_normalizar_a_saida_nova_da_a_saida_antiga(texto: str) -> None:
    """Nenhum enfraquecimento: a forma normalizada do texto gravado é exatamente o que a
    pseudonimização antiga gravava (os mesmos CPFs trocados, nos mesmos lugares)."""
    novo = pseudonimizar_preservando(texto, CHAVE)

    antigo = pseudonimizar_texto(texto, CHAVE)
    assert _ascii(novo) == antigo
    assert contem_cpf(novo) == contem_cpf(antigo)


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
