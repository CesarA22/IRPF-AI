"""Avaliação do Extrator (#91) em documentos sintéticos: meta e saída sem PII."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from irpf_ai.pipelines.avaliacao_extrator import CHAVE_AVALIACAO, META, avaliar, ingerir, markdown
from irpf_ai.pipelines.documentos_sinteticos import (
    ARMADILHAS_DARF,
    ARMADILHAS_FINANCEIRO,
    ARMADILHAS_INFORME,
    ARMADILHAS_RECIBO,
    DocSintetico,
    lote,
)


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
