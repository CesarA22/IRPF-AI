"""Ponto de entrada da fila do Extrator (#91, ADR 0009): recusas antes de tocar banco ou grafo."""

from __future__ import annotations

import pytest

from irpf_ai.core.config import Settings
from irpf_ai.pipelines import extrator_processar
from tests.conftest import TEST_ENV


def test_recusa_ambiente_diferente_do_container(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None, **TEST_ENV)  # type: ignore[arg-type]
    monkeypatch.setattr("irpf_ai.core.config.get_settings", lambda: settings)
    chamado: list[object] = []
    monkeypatch.setattr(extrator_processar, "rodar", lambda *a: chamado.append(a))
    assert extrator_processar.main(["--env", "development"]) == 2  # APP_ENV é "test"
    assert chamado == []


@pytest.mark.parametrize(
    "argv", [["--env", "production"], ["--env", "development", "--limite", "0"]]
)
def test_recusa_production_e_limite_invalido(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        extrator_processar.main(argv)
