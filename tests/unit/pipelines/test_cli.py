from __future__ import annotations

import json
from functools import partial
from pathlib import Path

import httpx
import pytest

from irpf_ai.llm import FakeLLMGateway, LLMConfigError, load_prompt
from irpf_ai.pipelines import __main__ as cli
from irpf_ai.pipelines.__main__ import _parser, main
from irpf_ai.pipelines.coleta.crawler import BuscadorEducado
from irpf_ai.pipelines.config import ConfigFontes
from irpf_ai.pipelines.extracao.treinamento import PROMPT_VISAO
from tests.unit.pipelines.apoio import slides_sinteticos
from tests.unit.pipelines.test_crawler import Site
from tests.unit.pipelines.test_treinamento import LEITURA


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


def test_extracao_do_treinamento_sem_visao_grava_jsonl(tmp_path: Path) -> None:
    pasta = tmp_path / "conhecimento"
    pasta.mkdir()
    (pasta / "Treinamento DIRPF 2026 - teste.pdf").write_bytes(slides_sinteticos())
    dados = tmp_path / "data"
    argv = ["extracao", "--fonte", "treinamento", "--sem-visao", "--knowledge-dir", str(tmp_path)]
    assert main([*argv, "--data-dir", str(dados)]) == 0
    saidas = list((dados / "raw" / "treinamento").glob("*/unidades.jsonl"))
    assert len(saidas) == 1
    assert len(saidas[0].read_text(encoding="utf-8").splitlines()) == 3


def test_treinamento_exige_knowledge_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KNOWLEDGE_DIR", raising=False)
    with pytest.raises(SystemExit, match="KNOWLEDGE_DIR"):
        main(["extracao", "--fonte", "treinamento", "--data-dir", str(tmp_path)])


def _pasta_treinamento(tmp_path: Path) -> None:
    pasta = tmp_path / "conhecimento"
    pasta.mkdir()
    (pasta / "Treinamento DIRPF 2026 - teste.pdf").write_bytes(slides_sinteticos())


def test_extracao_com_visao_resume_uso_e_fecha_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = FakeLLMGateway({PROMPT_VISAO[0]: LEITURA})
    monkeypatch.setattr(cli, "_abrir_visao", lambda: (gateway, load_prompt(*PROMPT_VISAO), "fake"))
    _pasta_treinamento(tmp_path)
    argv = ["extracao", "--fonte", "treinamento", "--knowledge-dir", str(tmp_path)]
    assert main([*argv, "--data-dir", str(tmp_path / "data")]) == 0

    saida = json.loads(capsys.readouterr().out)["treinamento"]
    assert saida["via_visao"] == 1
    uso = saida["uso_llm"]
    assert (uso["chamadas"], uso["custo_usd"], uso["cache_hits"]) == (1, 0.0, 0)
    assert uso["tokens_entrada"] > 0  # o fake estima tokens
    assert uso["tokens_saida"] > 0
    assert uso["chamadas_sem_preco"] == 0
    assert gateway.closed


def test_visao_sem_configuracao_falha_com_mensagem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = FakeLLMGateway({PROMPT_VISAO[0]: LLMConfigError("OPENAI_MODEL_VISION ausente")})
    monkeypatch.setattr(cli, "_abrir_visao", lambda: (gateway, load_prompt(*PROMPT_VISAO), "fake"))
    _pasta_treinamento(tmp_path)
    argv = ["extracao", "--fonte", "treinamento", "--knowledge-dir", str(tmp_path)]
    with pytest.raises(SystemExit, match="OPENAI_MODEL_VISION"):
        main([*argv, "--data-dir", str(tmp_path / "data")])
    assert gateway.closed
    assert not list((tmp_path / "data").rglob("unidades.jsonl"))  # nada publicado


def test_visao_sem_variaveis_orienta_railway_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    def sem_variaveis() -> None:
        raise ValidationError.from_exception_data("Settings", [])

    monkeypatch.setattr(cli, "get_settings", sem_variaveis)
    with pytest.raises(SystemExit, match="railway run"):
        cli._abrir_visao()


def test_reexecucao_usa_o_cache_de_visao_ate_com_sem_visao(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = FakeLLMGateway({PROMPT_VISAO[0]: LEITURA})
    monkeypatch.setattr(cli, "_abrir_visao", lambda: (gateway, load_prompt(*PROMPT_VISAO), "m"))
    _pasta_treinamento(tmp_path)
    base = ["extracao", "--fonte", "treinamento", "--knowledge-dir", str(tmp_path)]
    dados = ["--data-dir", str(tmp_path / "data")]
    assert main([*base, *dados]) == 0
    assert list((tmp_path / "data" / "cache" / "visao").glob("*.json"))
    capsys.readouterr()

    assert main([*base, *dados, "--sem-visao"]) == 0
    saida = json.loads(capsys.readouterr().out)["treinamento"]
    assert (saida["via_visao"], saida["leituras_em_cache"], saida["pendentes_visao"]) == (1, 1, 0)
    assert len(gateway.calls) == 1


def test_cota_esgotada_aborta_sem_sobrescrever_o_jsonl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from irpf_ai.llm import LLMQuotaError

    _pasta_treinamento(tmp_path)
    dados = tmp_path / "data"
    base = ["extracao", "--fonte", "treinamento", "--knowledge-dir", str(tmp_path)]
    assert main([*base, "--sem-visao", "--data-dir", str(dados)]) == 0
    [jsonl] = list(dados.rglob("unidades.jsonl"))
    antes = jsonl.read_bytes()

    gateway = FakeLLMGateway({PROMPT_VISAO[0]: LLMQuotaError("insufficient_quota")})
    monkeypatch.setattr(cli, "_abrir_visao", lambda: (gateway, load_prompt(*PROMPT_VISAO), "m"))
    with pytest.raises(SystemExit, match=r"sem crédito .*: 1 slide\(s\) de print pendente"):
        main([*base, "--data-dir", str(dados)])
    assert jsonl.read_bytes() == antes
    assert gateway.closed
