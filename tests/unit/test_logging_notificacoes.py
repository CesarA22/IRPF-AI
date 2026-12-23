"""Notificações do servidor Neo4j no log (#44): só os campos seguros, nunca a consulta."""

import json
import logging
from typing import Any

import pytest
from neo4j import GqlStatusObject
from neo4j._debug._notification_printer import NotificationPrinter

from irpf_ai.core.logging import configure_logging

# O que NÃO pode sair: o texto da consulta (com um literal) e o objeto do driver.
LITERAL = "marcador-literal-da-consulta"
CONSULTA = f"MATCH (n:TipoItem) WHERE n.naoexiste = $valor RETURN '{LITERAL}' AS x"
CPF = "529.982.247-25"


def _notificacao(
    *, posicao: dict[str, int] | None = None, descricao: str | None = None
) -> GqlStatusObject:
    diagnostico: dict[str, Any] = {"_severity": "WARNING", "_classification": "UNRECOGNIZED"}
    if posicao is not None:
        diagnostico["_position"] = posicao
    return GqlStatusObject._from_status_metadata(
        {
            "gql_status": "01N52",
            "status_description": descricao
            or "warn: unknown property key. The property `naoexiste` does not exist.",
            "diagnostic_record": diagnostico,
        }
    )


def _logar(argumento: object, logger: str = "neo4j.notifications") -> None:
    logging.getLogger(logger).warning("Received notification from DBMS server: %s", argumento)


def _evento_json(out: str) -> dict[str, Any]:
    linhas = [json.loads(linha) for linha in out.splitlines() if linha.strip()]
    return linhas[-1]


def test_notificacao_vira_evento_com_os_campos_seguros_em_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(level="INFO", json_logs=True)
    posicao = {"line": 1, "column": 20, "offset": 19}

    _logar(NotificationPrinter(_notificacao(posicao=posicao), CONSULTA, one_line=True))

    out = capsys.readouterr().out
    evento = _evento_json(out)
    assert evento["event"] == "neo4j_notificacao"
    assert evento["logger"] == "neo4j.notifications"
    assert evento["level"] == "warning"
    assert evento["neo4j_gql_status"] == "01N52"
    assert "`naoexiste` does not exist" in evento["neo4j_descricao"]
    assert (evento["neo4j_severidade"], evento["neo4j_classificacao"]) == (
        "WARNING",
        "UNRECOGNIZED",
    )
    assert (evento["neo4j_linha"], evento["neo4j_coluna"], evento["neo4j_offset"]) == (1, 20, 19)
    assert LITERAL not in out
    assert "$valor" not in out
    assert "NotificationPrinter" not in out
    assert "GqlStatusObject" not in out


def test_notificacao_no_console_tem_os_campos_e_nao_a_consulta(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(level="INFO", json_logs=False)

    _logar(NotificationPrinter(_notificacao(), CONSULTA, one_line=False))

    out = capsys.readouterr().out
    assert "neo4j_notificacao" in out
    assert "01N52" in out
    assert "UNRECOGNIZED" in out
    assert LITERAL not in out
    assert "MATCH" not in out


def test_sem_posicao_os_campos_de_posicao_ficam_de_fora(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(level="INFO", json_logs=True)

    _logar(NotificationPrinter(_notificacao(), CONSULTA))

    evento = _evento_json(capsys.readouterr().out)
    assert evento["neo4j_gql_status"] == "01N52"
    assert not {"neo4j_linha", "neo4j_coluna", "neo4j_offset"} & evento.keys()


def test_descricao_passa_pela_mascara_e_tem_limite(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="INFO", json_logs=True)
    descricao = f"warn: algo com {CPF} " + "x" * 2000

    _logar(NotificationPrinter(_notificacao(descricao=descricao), CONSULTA))

    evento = _evento_json(capsys.readouterr().out)
    assert CPF not in evento["neo4j_descricao"]
    assert len(evento["neo4j_descricao"]) <= 500


class _Desconhecido:
    def __str__(self) -> str:
        return LITERAL

    __repr__ = __str__


def test_argumento_desconhecido_no_logger_de_notificacoes_nao_vira_texto(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Se o driver mudar o objeto, sai o evento sem campos, nunca o str() dele."""
    configure_logging(level="INFO", json_logs=True)

    _logar(_Desconhecido())

    out = capsys.readouterr().out
    assert _evento_json(out)["event"] == "neo4j_notificacao"
    assert LITERAL not in out


def test_outros_loggers_seguem_a_regra_geral(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="INFO", json_logs=True)

    _logar(NotificationPrinter(_notificacao(), CONSULTA), logger="outro.modulo")

    out = capsys.readouterr().out
    evento = _evento_json(out)
    assert evento["event"].startswith("Received notification from DBMS server: ")
    assert "neo4j_gql_status" not in evento
    assert LITERAL not in out


def test_campo_neo4j_de_outro_logger_nao_entra_no_evento(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Os campos só saem do tratamento dedicado: um `extra` de outro logger não os injeta."""
    configure_logging(level="INFO", json_logs=True)

    logging.getLogger("outro.modulo").warning("x", extra={"neo4j_descricao": LITERAL})

    out = capsys.readouterr().out
    assert LITERAL not in out
