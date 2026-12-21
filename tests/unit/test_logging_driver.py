"""O protocolo do driver Neo4j não loga parâmetros, nem com a aplicação em DEBUG."""

import logging

import pytest

from irpf_ai.core.logging import configure_logging

MARCADOR = "marcador-sintetico-de-parametro"


@pytest.mark.parametrize("json_logs", [True, False])
def test_protocolo_do_neo4j_fica_em_warning_mesmo_em_debug(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    configure_logging(level="DEBUG", json_logs=json_logs)
    io = logging.getLogger("neo4j.io")

    io.debug("[#0000]  C: RUN %r %r", "RETURN $texto AS texto", {"texto": MARCADOR})
    io.info("[#0000]  S: RECORD %r", [MARCADOR])
    logging.getLogger("neo4j.pool").debug("[#0000]  _: <POOL> controle")

    out = capsys.readouterr().out
    assert MARCADOR not in out
    assert "<POOL> controle" in out  # o resto do driver continua visível em DEBUG
    assert io.getEffectiveLevel() == logging.WARNING
