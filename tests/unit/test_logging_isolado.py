"""A configuração do logging não passa de um teste para outro (#223)."""

import logging

import pytest
import structlog

from irpf_ai.core.logging import configure_logging, get_logger


@pytest.mark.parametrize("vez", [1, 2])
def test_o_que_um_teste_configura_nao_chega_ao_seguinte(vez: int) -> None:
    """As duas vezes sujam o logging como a app e o CLI de `pipelines` em sequência. Sem a
    fixture do conftest, a segunda (ou qualquer teste depois) quebra já no primeiro evento."""
    raiz = logging.getLogger()
    antes = (list(raiz.handlers), raiz.level)
    get_logger("teste").info("evento", vez=vez)  # 'PrintLogger' object has no attribute 'name'

    configure_logging(level="DEBUG")
    structlog.configure(logger_factory=structlog.PrintLoggerFactory())

    assert (list(raiz.handlers), raiz.level) != antes  # sujou mesmo
    with pytest.raises(AttributeError, match="name"):
        get_logger("teste").info("evento")
