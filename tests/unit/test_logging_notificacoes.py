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
    *, posicao: dict[str, int] | None = None, descricao: str | None = None, status: str = "01N52"
) -> GqlStatusObject:
    diagnostico: dict[str, Any] = {"_severity": "WARNING", "_classification": "UNRECOGNIZED"}
    if posicao is not None:
        diagnostico["_position"] = posicao
    return GqlStatusObject._from_status_metadata(
        {
            "gql_status": status,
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
    configure_logging(level="DEBUG", json_logs=True)
    posicao = {"line": 1, "column": 20, "offset": 19}

    _logar(NotificationPrinter(_notificacao(posicao=posicao), CONSULTA, one_line=True))

    out = capsys.readouterr().out
    evento = _evento_json(out)
    assert evento["event"] == "neo4j_notificacao"
    assert evento["logger"] == "neo4j.notifications"
    assert evento["level"] == "debug"  # nome inexistente sai em DEBUG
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
    configure_logging(level="DEBUG", json_logs=False)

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
    configure_logging(level="DEBUG", json_logs=True)

    _logar(NotificationPrinter(_notificacao(), CONSULTA))

    evento = _evento_json(capsys.readouterr().out)
    assert evento["neo4j_gql_status"] == "01N52"
    assert not {"neo4j_linha", "neo4j_coluna", "neo4j_offset"} & evento.keys()


def test_descricao_passa_pela_mascara_e_tem_limite(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="DEBUG", json_logs=True)
    descricao = f"warn: algo com {CPF} " + "x" * 2000

    _logar(NotificationPrinter(_notificacao(descricao=descricao), CONSULTA))

    evento = _evento_json(capsys.readouterr().out)
    assert CPF not in evento["neo4j_descricao"]
    assert len(evento["neo4j_descricao"]) <= 500


@pytest.mark.parametrize("json_logs", [True, False])
def test_cpf_na_borda_do_limite_e_mascarado_antes_do_corte(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    """Revisão do Lince no #160: 487 letras, espaço e o CPF atravessando os 500 caracteres.
    Cortar antes de mascarar deixava os 12 primeiros caracteres do CPF em claro."""
    configure_logging(level="DEBUG", json_logs=json_logs)
    descricao = "x" * 487 + " " + CPF + " fim"

    _logar(NotificationPrinter(_notificacao(descricao=descricao), CONSULTA))

    out = capsys.readouterr().out
    assert CPF not in out
    assert CPF[:7] not in out  # nem o começo: "529.982"
    assert "52998224725"[:6] not in out


@pytest.mark.parametrize("json_logs", [True, False])
def test_status_fora_da_lista_fechada_sai_sem_descricao(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    """03N90 (produto cartesiano) traz o padrão da consulta, com literais, na descrição."""
    configure_logging(level="DEBUG", json_logs=json_logs)
    descricao = f"info: cartesian product. The disconnected patterns `(n {{k: '{LITERAL}'}})` ..."

    _logar(NotificationPrinter(_notificacao(status="03N90", descricao=descricao), CONSULTA))

    out = capsys.readouterr().out
    assert LITERAL not in out
    assert "03N90" in out
    assert "neo4j_descricao" not in out
    if json_logs:
        evento = _evento_json(out)
        assert (evento["neo4j_severidade"], evento["neo4j_classificacao"]) == (
            "WARNING",
            "UNRECOGNIZED",
        )


class _Desconhecido:
    def __str__(self) -> str:
        return LITERAL

    __repr__ = __str__


def test_argumento_desconhecido_no_logger_de_notificacoes_nao_vira_texto(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Se o driver mudar o objeto, sai o evento sem campos, nunca o str() dele."""
    configure_logging(level="DEBUG", json_logs=True)

    _logar(_Desconhecido())

    out = capsys.readouterr().out
    assert _evento_json(out)["event"] == "neo4j_notificacao"
    assert LITERAL not in out


def test_outros_loggers_seguem_a_regra_geral(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="DEBUG", json_logs=True)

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
    configure_logging(level="DEBUG", json_logs=True)

    logging.getLogger("outro.modulo").warning("x", extra={"neo4j_descricao": LITERAL})

    out = capsys.readouterr().out
    assert LITERAL not in out


# ------------------------------------- nome inexistente só em DEBUG (ruído em staging)


@pytest.mark.parametrize("status", ["01N50", "01N51", "01N52"])
@pytest.mark.parametrize("json_logs", [True, False])
def test_nome_inexistente_nao_sai_fora_de_debug(
    capsys: pytest.CaptureFixture[str], status: str, json_logs: bool
) -> None:
    """As consultas leem de propósito o que pode ainda não existir num ambiente (ex.: o
    Apontamento antes da primeira rodada): cada leitura dava um aviso. Em INFO, nada sai."""
    configure_logging(level="INFO", json_logs=json_logs)

    _logar(NotificationPrinter(_notificacao(status=status), CONSULTA))

    assert "neo4j_notificacao" not in capsys.readouterr().out


def test_nome_inexistente_sai_em_debug_com_os_campos(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="DEBUG", json_logs=True)

    _logar(NotificationPrinter(_notificacao(status="01N51"), CONSULTA))

    evento = _evento_json(capsys.readouterr().out)
    assert (evento["level"], evento["neo4j_gql_status"]) == ("debug", "01N51")
    assert "neo4j_descricao" in evento


def test_outros_status_seguem_no_nivel_do_servidor(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="INFO", json_logs=True)

    _logar(NotificationPrinter(_notificacao(status="03N90"), CONSULTA))

    evento = _evento_json(capsys.readouterr().out)
    assert (evento["level"], evento["neo4j_gql_status"]) == ("warning", "03N90")
