from __future__ import annotations

from pathlib import Path

import pytest

from irpf_ai.pipelines.legislacao import (
    ConfigLegislacao,
    grafo,
    identificar,
    ler_pasta,
    plano_legislacao,
)
from irpf_ai.pipelines.manifesto import classificar
from tests.unit.pipelines.test_legislacao import HTML

HTML_15270 = """<html><body>
<p>LEI Nº 15.270, DE 26 DE NOVEMBRO DE 2025</p>
<p>Art. 1º Texto sintético do primeiro artigo da lei alteradora.</p>
</body></html>""".encode("cp1252")

CFG = ConfigLegislacao.model_validate(
    {
        "leis": [
            {
                "numero": "9250",
                "url": "https://www.planalto.gov.br/ccivil_03/leis/l9250.htm",
                "arquivo": "*9250*.htm*",
            },
            {
                "numero": "15270",
                "url": "https://www.planalto.gov.br/x/l15270.htm",
                "arquivo": "*15270*.htm*",
            },
            {
                "numero": "7713",
                "url": "https://www.planalto.gov.br/x/l7713.htm",
                "arquivo": "*7713*.htm*",
            },
        ]
    }
)


@pytest.fixture
def pasta(tmp_path: Path) -> Path:
    (tmp_path / "l9250.htm").write_bytes(HTML)
    (tmp_path / "L15270.htm").write_bytes(HTML_15270)
    return tmp_path


def test_identifica_urn_e_data_pelo_titulo() -> None:
    urn, titulo, data = identificar(HTML, "9250")
    assert (urn, data) == ("urn:lex:br:federal:lei:1995-12-26;9250", "1995-12-26")
    assert titulo == "Lei nº 9.250, de 26/12/1995"
    with pytest.raises(ValueError, match="não encontrado"):
        identificar(HTML, "7713")


def test_le_a_pasta_com_url_captura_e_hash(pasta: Path) -> None:
    leis, faltam = ler_pasta(pasta, CFG)
    assert [lei.numero for lei in leis] == ["9250", "15270"]
    assert faltam == ["7713"]
    assert leis[0].url.startswith("https://www.planalto.gov.br/")
    assert len(leis[0].hash_origem) == 64


def test_grafo_com_altera_entre_leis_carregadas(pasta: Path) -> None:
    leis, _ = ler_pasta(pasta, CFG)
    nos, rels = grafo(leis)
    altera = {(r.de[1], r.para[1], r.props["tipo"]) for r in rels if r.tipo == "ALTERA"}
    u9250 = "urn:lex:br:federal:lei:1995-12-26;9250"
    u15270 = "urn:lex:br:federal:lei:2025-11-26;15270"
    assert (u15270, f"{u9250}!art2_par3", "redacao") in altera
    assert (u15270, f"{u9250}!art6-A_cpt", "inclusao") in altera
    # a revogação pela 14.754 não vira ALTERA: essa lei não está carregada
    assert all(not p.endswith("!art2_par4") for _, p, _ in altera)
    revogado = next(n for n in nos if n.chave == f"{u9250}!art2_par4")
    assert (revogado.props["situacao"], revogado.props["ano_fim"]) == ("revogado", 2023)
    fontes = [n for n in nos if n.label == "Fonte"]
    assert {f.props["tipo"] for f in fontes} == {"lei"}
    assert all(f.props["carga"] == "legislacao" for f in fontes)


def test_plano_com_dono_e_guardas(pasta: Path) -> None:
    leis, _ = ler_pasta(pasta, CFG)
    plano = plano_legislacao(leis, "development")
    cyphers = [c["cypher"] for c in plano["comandos"]]
    assert all("WHERE NOT EXISTS" in c for c in cyphers if "MERGE (a)-[r:" in c)
    assert any(c["guarda"] for c in plano["comandos"])
    assert not any("DETACH DELETE" in c for c in cyphers)


def test_manifesto_classifica_a_pasta_de_legislacao() -> None:
    assert classificar("legislacao/l9250.htm") == "fonte_normativa"
