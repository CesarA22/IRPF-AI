from __future__ import annotations

from pathlib import Path

import pytest

from irpf_ai.pipelines.__main__ import _parser, main


def test_env_vem_depois_da_etapa() -> None:
    args = _parser().parse_args(["coleta", "--env", "development", "--max-paginas", "3"])
    assert (args.etapa, args.env, args.max_paginas) == ("coleta", "development", 3)


def test_extracao_sem_snapshot_falha_com_mensagem(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="rode a coleta antes"):
        main(["extracao", "--env", "development", "--data-dir", str(tmp_path)])
