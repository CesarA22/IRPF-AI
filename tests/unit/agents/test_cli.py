import json

import pytest

from irpf_ai.agents.answer.__main__ import main
from irpf_ai.core import config
from tests.conftest import TEST_ENV


def test_cli_json_sai_puro_no_stdout_mesmo_com_log_de_abstencao(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for chave, valor in TEST_ENV.items():
        if valor is None:
            monkeypatch.delenv(chave.upper(), raising=False)
        else:
            monkeypatch.setenv(chave.upper(), str(valor))
    config.get_settings.cache_clear()
    try:
        codigo = main(["Qual a cor do céu?", "--json"])  # sem regra: abstém sem tocar o grafo
    finally:
        config.get_settings.cache_clear()

    saida = capsys.readouterr()
    assert codigo == 0
    resultado = json.loads(saida.out)
    assert resultado["abstention_reason"] == "sem_contexto"
    assert "agente_abstencao" in saida.err
