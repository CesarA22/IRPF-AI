"""O trecho da busca (#265): achado na forma NFKC, cortado do texto como foi gravado."""

import pytest

from irpf_ai.db.conversas import trecho_em_volta


@pytest.mark.parametrize(
    ("texto", "termo", "trecho"),
    [
        ("Pelo art. 1º da Lei 7.713, entra?", "art. 1o", "Pelo art. 1º da Lei 7.713, entra?"),
        ("Pelo art. 1º da Lei 7.713, entra?", "ART. 1º", "Pelo art. 1º da Lei 7.713, entra?"),
        ("O imóvel de 80 m² no exterior", "80 m2", "O imóvel de 80 m² no exterior"),
        ("Jose\u0301 e Maria", "josé", "Jose\u0301 e Maria"),  # NFD gravado, NFC buscado
        ("Lei nº 9.250", "no 9.250", "Lei nº 9.250"),
    ],
)
def test_trecho_com_os_sinais(texto: str, termo: str, trecho: str) -> None:
    assert trecho_em_volta(texto, termo) == trecho


def test_trecho_longo_corta_em_volta_do_achado_no_original() -> None:
    texto = "x" * 200 + " art. 1º " + "y" * 200
    trecho = trecho_em_volta(texto, "art. 1o", tamanho=20)
    assert trecho is not None
    assert "art. 1º" in trecho
    assert trecho.startswith("…")
    assert trecho.endswith("…")


@pytest.mark.parametrize("termo", ["art. 2o", ""])
def test_sem_achado_nao_ha_trecho(termo: str) -> None:
    assert trecho_em_volta("Pelo art. 1º da Lei", termo) is None
