"""Nenhum CPF/CNPJ em claro passa pelo logger, venha de onde vier."""

import json
import logging
from dataclasses import dataclass

import pytest

from irpf_ai.core.logging import REDACTED, configure_logging, get_logger

CPF = "52998224725"
CPF_PONTUADO = "529.982.247-25"
CNPJ_PONTUADO = "11.222.333/0001-81"
PROIBIDOS = (CPF, CPF_PONTUADO, "529982247", CNPJ_PONTUADO, "11222333000181")


@dataclass
class _Pessoa:
    nome: str
    documento: str


def _saida_sem_documentos(out: str) -> None:
    for proibido in PROIBIDOS:
        assert proibido not in out


@pytest.mark.parametrize("json_logs", [True, False])
def test_structlog_mascara_em_todo_lugar(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    configure_logging(json_logs=json_logs)
    log = get_logger("teste")

    log.info(f"processando {CPF_PONTUADO}")
    log.info(
        "evento",
        doc=CPF,
        doc_int=int(CPF),
        aninhado={"lista": [CPF_PONTUADO, {"x": CNPJ_PONTUADO}], "tupla": (CPF,)},
        objeto=_Pessoa(nome="Fulano Sintético", documento=CPF),
    )
    try:
        raise ValueError(CPF)
    except ValueError:
        log.exception(f"falhou {CPF}")

    _saida_sem_documentos(capsys.readouterr().out)


def test_stdlib_tambem_e_mascarada(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(json_logs=True)
    logging.getLogger("neo4j").warning("consulta com %s e %s", CPF, CNPJ_PONTUADO)

    out = capsys.readouterr().out
    _saida_sem_documentos(out)
    (event,) = [json.loads(line) for line in out.splitlines()]
    assert event["event"] == "consulta com <cpf> e <cnpj>"


@pytest.mark.parametrize(
    "campo",
    [
        "cpf",
        "CPF",
        "cpf_titular",
        "senha",
        "password",
        "neo4j_password",
        "api_key",
        "openai_api_key",
        "pseudonimo_key",
        "authorization",
        "token",
        "access_token",
    ],
)
def test_campos_sensiveis_pelo_nome(capsys: pytest.CaptureFixture[str], campo: str) -> None:
    configure_logging(json_logs=True)
    get_logger("teste").info("evento", **{campo: "valor-secreto"}, aninhado={campo: "x-secreto"})

    out = capsys.readouterr().out
    assert "secreto" not in out
    (event,) = [json.loads(line) for line in out.splitlines()]
    assert event[campo] == REDACTED
    assert event["aninhado"][campo] == REDACTED


def test_campos_comuns_continuam_legiveis(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(json_logs=True)
    get_logger("teste").info(
        "evento", max_tokens=512, valor="R$ 1.234,56", request_id="abc", total=10, duracao=1.5
    )

    (event,) = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert event["max_tokens"] == 512
    assert event["valor"] == "R$ 1.234,56"
    assert event["request_id"] == "abc"
    assert event["total"] == 10
