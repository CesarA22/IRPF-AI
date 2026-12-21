from __future__ import annotations

import json
from functools import partial
from pathlib import Path

import httpx
import pytest

from irpf_ai.pipelines import __main__ as cli
from irpf_ai.pipelines.__main__ import _parser, main
from irpf_ai.pipelines.coleta.crawler import BuscadorEducado
from irpf_ai.pipelines.config import ConfigFontes
from tests.unit.pipelines.test_crawler import Site


def test_env_vem_depois_da_etapa() -> None:
    args = _parser().parse_args(["coleta", "--env", "development", "--max-paginas", "3"])
    assert (args.etapa, args.env, args.max_paginas) == ("coleta", "development", 3)


def test_extracao_sem_snapshot_falha_com_mensagem(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="rode a coleta antes"):
        main(["extracao", "--env", "development", "--data-dir", str(tmp_path)])


def test_amostra_vai_para_snapshot_proprio_e_extrai_com_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    config_fontes: ConfigFontes,
) -> None:
    """Roteiro do PR: coleta de amostra, depois extração com ``--snapshot <data>-amostra``."""
    site = Site()
    monkeypatch.setattr(cli, "carregar_config", lambda _caminho: config_fontes)
    monkeypatch.setattr(
        cli,
        "novo_cliente",
        lambda cfg: httpx.Client(
            transport=httpx.MockTransport(site.handler), headers={"User-Agent": cfg.user_agent}
        ),
    )
    monkeypatch.setattr(cli, "BuscadorEducado", partial(BuscadorEducado, relogio=site.relogio))
    dados = str(tmp_path / "data")
    amostra = ["coleta", "--data-dir", dados, "--max-paginas", "2", "--sem-perguntao"]
    assert main(amostra) == 0
    snapshot = Path(json.loads(capsys.readouterr().out)["snapshot"])  # stdout só tem o JSON
    assert snapshot.name.endswith("-amostra")

    with pytest.raises(SystemExit, match="rode a coleta antes"):  # amostra não é o padrão
        main(["extracao", "--fonte", "receita", "--data-dir", dados])
    extracao = ["extracao", "--fonte", "receita", "--data-dir", dados]
    assert main([*extracao, "--snapshot", snapshot.name]) == 0
    saida = json.loads(capsys.readouterr().out)["receita"]
    assert saida["paginas"] == 2
    assert (snapshot / "unidades.jsonl").is_file()
