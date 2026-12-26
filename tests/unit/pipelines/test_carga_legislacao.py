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


def test_lei_sem_artigos_e_recusada_e_a_carga_parcial_e_aceita(pasta: Path, tmp_path: Path) -> None:
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    (vazia / "l9250.htm").write_bytes(
        b"<html><body><p>LEI N\xba 9.250, DE 26 DE DEZEMBRO DE 1995</p><p>Sem artigos.</p></body></html>"
    )
    with pytest.raises(ValueError, match="nenhum artigo"):
        ler_pasta(vazia, CFG)
    leis, faltam = ler_pasta(pasta, CFG)
    assert faltam == ["7713"]
    plano = plano_legislacao(leis, "development")  # carga parcial: as presentes
    varredura = [c["cypher"] for c in plano["comandos"] if "DELETE r" in c["cypher"]]
    assert varredura
    assert all("m.fonte_id IN $fontes" in c for c in varredura)  # as duas pontas presentes


def test_cli_carrega_as_leis_presentes(
    pasta: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from irpf_ai.pipelines import __main__ as cli
    from irpf_ai.pipelines import legislacao as mod

    raiz = tmp_path / "conhecimento"
    (raiz / "legislacao").mkdir(parents=True)
    for arquivo in pasta.glob("*.htm"):
        (raiz / "legislacao" / arquivo.name).write_bytes(arquivo.read_bytes())
    monkeypatch.setattr(mod, "carregar_config", lambda *a: CFG)
    enviados: list[object] = []
    monkeypatch.setattr(cli, "executar_no_railway", lambda *a: enviados.append(a) or {})
    base = ["legislacao", "--knowledge-dir", str(raiz), "--data-dir", str(tmp_path / "d")]
    assert cli.main(base) == 0  # diagnóstico
    assert enviados == []
    assert cli.main([*base, "--carregar"]) == 0  # a 7.713 falta: carrega as presentes
    assert len(enviados) == 1


@pytest.mark.parametrize(
    "corpo",
    [
        "<p>Art. 1º Abertura.</p><p>“Art. 16-A. Citação sem fecho.</p><p>Art. 2º Próprio.</p>",
        # reprodução do Lince (#152, rodada 2): duas citações de aspas retas
        '<p>Art. 1º Abertura.</p><p>"Art. 16-A. Citação"</p><p>Art. 2º Próprio.</p>'
        '<p>"Art. 16-B. Outra citação." (NR)</p><p>Art. 3º Próprio.</p>',
    ],
)
def test_citacao_aberta_recusa_a_carga_sem_escrever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, corpo: str
) -> None:
    from irpf_ai.pipelines import __main__ as cli
    from irpf_ai.pipelines import legislacao as mod

    raiz = tmp_path / "conhecimento"
    (raiz / "legislacao").mkdir(parents=True)
    (raiz / "legislacao" / "L15270.htm").write_bytes(
        f"<html><body><p>LEI Nº 15.270, DE 26 DE NOVEMBRO DE 2025</p>{corpo}</body></html>".encode(
            "cp1252"
        )
    )
    monkeypatch.setattr(mod, "carregar_config", lambda *a: CFG)
    enviados: list[object] = []
    monkeypatch.setattr(cli, "executar_no_railway", lambda *a: enviados.append(a) or {})
    base = ["legislacao", "--knowledge-dir", str(raiz), "--data-dir", str(tmp_path / "d")]
    with pytest.raises(SystemExit, match="citação"):
        cli.main([*base, "--carregar"])
    assert enviados == []  # nada vai para o banco


def test_altera_de_revogacao_vai_para_a_urn_principal(tmp_path: Path) -> None:
    """Review do Lince no #175: com a revogação em linha própria, o ALTERA de revogação aponta
    para a URN principal (revogada), não para a redação anterior encerrada."""
    html = HTML.replace(
        "<p>Parágrafo único. Parágrafo único do artigo 6º-A.</p>".encode("cp1252"),
        "<p>§ 1º A. (Incluído pela Lei nº 12.469, de 2011)</p>"
        "<p>§ 1º (Revogado pela Lei nº 15.270, de 2025)</p>".encode("cp1252"),
    )
    (tmp_path / "l9250.htm").write_bytes(html)
    (tmp_path / "L15270.htm").write_bytes(HTML_15270)
    leis, _ = ler_pasta(tmp_path, CFG)
    nos, rels = grafo(leis)
    principal = "urn:lex:br:federal:lei:1995-12-26;9250!art6-A_par1"
    d = next(n.props for n in nos if n.props.get("id") == principal)
    assert (d["situacao"], d["ano_fim"]) == ("revogado", 2025)
    altera = [(r.para[1], r.props["tipo"]) for r in rels if r.tipo == "ALTERA"]
    assert (principal, "revogacao") in altera
    assert (f"{principal}@redacao1", "revogacao") not in altera
