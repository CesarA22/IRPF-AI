"""Avaliação do Extrator (#91) em documentos sintéticos: meta e saída sem PII."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from irpf_ai.pipelines.avaliacao_extrator import CHAVE_AVALIACAO, META, avaliar, ingerir, markdown
from irpf_ai.pipelines.documentos_sinteticos import (
    ARMADILHAS_ATA,
    ARMADILHAS_DARF,
    ARMADILHAS_FINANCEIRO,
    ARMADILHAS_FONTES,
    ARMADILHAS_INFORME,
    ARMADILHAS_RECIBO,
    ARMADILHAS_RELACAO,
    DocSintetico,
    lote,
)
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed


@pytest.fixture(scope="module")
def docs() -> list[DocSintetico]:
    return lote(8, semente=11)


def test_meta_por_grupo_e_armadilhas_em_revisao(docs: list[DocSintetico]) -> None:
    r = avaliar(docs)
    res = r.resumo()
    for tipo, dados in res["por_tipo"].items():
        assert all(t >= META for t in dados["grupos"].values()), (tipo, dados["grupos"])
        assert dados["limpos_em_revisao"] == [], tipo
    assert set(res["por_tipo"]["TD-INFORME-RENDIMENTOS-PJ"]["armadilhas_detectadas"]) == set(
        ARMADILHAS_INFORME
    )
    assert set(res["por_tipo"]["TD-DARF"]["armadilhas_detectadas"]) == set(ARMADILHAS_DARF)
    financeiro = res["por_tipo"]["TD-INFORME-FINANCEIRO"]["armadilhas_detectadas"]
    assert set(financeiro) == set(ARMADILHAS_FINANCEIRO)
    recibos = res["por_tipo"]["TD-RECIBO-DESPESA-DEDUTIVEL"]["armadilhas_detectadas"]
    assert set(recibos) == set(ARMADILHAS_RECIBO)
    fontes = res["por_tipo"]["TD-RELATORIO-FONTES-PAGADORAS"]["armadilhas_detectadas"]
    assert set(fontes) == set(ARMADILHAS_FONTES)
    darfs = res["por_tipo"]["TD-RELACAO-DARFS"]["armadilhas_detectadas"]
    assert set(darfs) == set(ARMADILHAS_RELACAO)
    atas = res["por_tipo"]["TD-ATA-APROVACAO-LUCROS"]["armadilhas_detectadas"]
    assert set(atas) == set(ARMADILHAS_ATA)
    assert r.atingiu_meta()


def test_ingestao_simulada_pseudonimiza_e_relatorio_nao_tem_pii(docs: list[DocSintetico]) -> None:
    doc = next(d for d in docs if d.tipo == "TD-INFORME-RENDIMENTOS-PJ" and d.esperado == "ok")
    entrada = ingerir(doc)
    texto = "\n".join(p.texto for p in entrada.paginas)
    cpf = doc.cpfs["beneficiario"]
    assert cpf not in texto.replace(".", "").replace("-", "")
    assert "<cpf:" in texto
    saida = markdown(avaliar(docs), 8, 11) + json.dumps(avaliar(docs).resumo())
    for d in docs:
        for c in d.cpfs.values():
            assert c not in saida
    assert "<cpf:" not in saida
    assert "Beneficiário Sintético" not in saida
    assert CHAVE_AVALIACAO.get_secret_value() not in saida


def test_pdf_sintetico_e_estavel(docs: list[DocSintetico]) -> None:
    assert docs[0].pdf() == docs[0].pdf()


def test_cli_extrator_avaliar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from irpf_ai.pipelines import __main__ as cli

    saida: list[str] = []
    monkeypatch.setattr(cli.sys.stdout, "write", saida.append)
    assert cli.main(["extrator-avaliar", "--n", "3", "--data-dir", str(tmp_path)]) == 0
    resultado = json.loads("".join(saida))
    assert resultado["atingiu_meta"] is True
    assert (tmp_path / "cache" / "avaliacao-extrator.md").exists()


def test_sem_amostra_limpa_nao_ha_meta_e_cli_recusa_n_menor_que_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from irpf_ai.pipelines import __main__ as cli

    assert avaliar(lote(0)).atingiu_meta() is False  # só armadilhas: nada a declarar
    for n in ("0", "-1"):
        with pytest.raises(SystemExit):
            cli.main(["extrator-avaliar", "--n", n, "--data-dir", str(tmp_path)])


# ------------------------------- gabarito de seções para o Classificador (#92, ADR 0008)


def test_secoes_do_gabarito_cabem_no_subsidia_do_seed() -> None:
    subsidia = {t.codigo: set(t.subsidia) for t in carregar_seed(DIR_PADRAO).tipos_documento}
    docs = [d for s in (7, 11, 23) for d in lote(10, semente=s)]
    for d in docs:
        if d.secoes is not None:
            assert d.secoes == tuple(sorted(set(d.secoes))), d.nome
            assert set(d.secoes) <= subsidia[d.tipo], (d.nome, d.secoes)


def test_secoes_seguem_o_cenario_combinado() -> None:
    docs = [d for s in (7, 11, 23, 31, 47) for d in lote(25, semente=s)]
    dezembro_pago_em_janeiro = 0
    for d in docs:
        g = d.gabarito
        if d.tipo in ("TD-RELATORIO-FONTES-PAGADORAS", "TD-RELACAO-DARFS"):
            assert d.secoes is None  # e-CAC (#132): fora do conjunto do Classificador por ora
        elif d.tipo == "TD-ATA-APROVACAO-LUCROS":
            assert d.secoes is None  # os cenários de ata do Classificador são outros (#222)
        elif d.tipo == "TD-RECIBO-DESPESA-DEDUTIVEL":
            assert d.secoes == (9,)
        elif d.tipo == "TD-INFORME-RENDIMENTOS-PJ":
            assert d.secoes is not None
            assert {3, 6, 8} <= set(d.secoes)
            assert (5 in d.secoes) == (g["lucros_dividendos"] > 0)
        elif d.tipo == "TD-INFORME-FINANCEIRO":
            assert d.secoes is not None
            assert 11 in d.secoes
            assert (5 in d.secoes) == (g["rendimentos_isentos"] > 0)
            assert (6 in d.secoes) == (g["rendimentos_exclusivos"] > 0)
            assert (8 in d.secoes) == (g["irrf"] > 0)  # sugestão do Lince no #120
        elif g["codigo_receita"] == "0211":
            assert d.secoes is None  # fora do conjunto do Classificador
        else:
            assert d.secoes is not None
            base = {"0190": 8, "4600": 13, "6015": 13}[str(g["codigo_receita"])]
            periodo, pago = g["periodo_apuracao"], g["data_arrecadacao"]
            assert isinstance(periodo, date)
            assert isinstance(pago, date)
            dezembro = periodo.month == 12 and (pago.year, pago.month) == (periodo.year + 1, 1)
            assert set(d.secoes) == {base} | ({12} if dezembro else set())
            dezembro_pago_em_janeiro += dezembro
    assert dezembro_pago_em_janeiro > 0  # o cenário existe nas sementes
