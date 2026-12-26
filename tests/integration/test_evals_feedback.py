"""Tabelas de evals (#16) e de feedback do playground (#15) contra um Postgres real."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from irpf_ai.db.evals import EvalCaseRecord, EvalRunRecord, gravar_rodada_eval
from irpf_ai.db.feedback import FeedbackRecord, gravar_feedback
from tests.integration.conftest import postgres_sql

pytestmark = pytest.mark.integration

CPF = "529.982.247-25"


def _com_engine(settings: Settings, acao: Callable[[AsyncEngine], Awaitable[Any]]) -> Any:
    async def rodar() -> Any:
        engine = create_async_engine(
            settings.database_url_async, connect_args=settings.postgres_connect_args
        )
        try:
            return await acao(engine)
        finally:
            await engine.dispose()

    return asyncio.run(rodar())


def _rodada(*casos: EvalCaseRecord) -> EvalRunRecord:
    return EvalRunRecord(
        alvo="offline",
        ambiente="test",
        golden="demo@abc123",
        total=len(casos),
        acertos=sum(c.acerto for c in casos),
        cobertura_citacao=1.0,
        numeros_divergentes=0,
        abstencoes_corretas=1,
        abstencoes_esperadas=1,
        abstencoes_indevidas=0,
        p50_ms=254.0,
        p95_ms=522.0,
        custo_usd=None,
        resumo={"total": len(casos), "p50_ms": 254.0},
        casos=casos,
        agent_version="respostas-0.1",
    )


def _caso(caso_id: str, *, acerto: bool = True) -> EvalCaseRecord:
    return EvalCaseRecord(
        caso_id=caso_id, acerto=acerto, abstencao="n/a", latencia_ms=12.5, request_id="req-1"
    )


def test_upgrade_cria_as_tabelas(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)

    tabelas = postgres_sql(
        postgres_isolado,
        "SELECT to_regclass('eval_run'), to_regclass('eval_case'), to_regclass('chat_feedback')",
    )
    assert all(tabela is not None for tabela in tabelas[0])
    head = migrate.head_revision(postgres_isolado)
    assert asyncio.run(migrate.current_revision(postgres_isolado)) == head


def test_rodada_e_casos_numa_transacao(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)

    run_id = _com_engine(
        postgres_isolado,
        lambda e: gravar_rodada_eval(e, _rodada(_caso("q1"), _caso("q2", acerto=False))),
    )

    assert postgres_sql(postgres_isolado, "SELECT total, acertos, custo_usd FROM eval_run") == [
        (2, 1, None)
    ]
    casos = postgres_sql(
        postgres_isolado,
        "SELECT caso_id, acerto, request_id FROM eval_case WHERE run_id = :r ORDER BY caso_id",
        {"r": run_id},
    )
    assert casos == [("q1", True, "req-1"), ("q2", False, "req-1")]


def test_caso_repetido_desfaz_a_rodada_inteira(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)

    with pytest.raises(IntegrityError):
        _com_engine(
            postgres_isolado, lambda e: gravar_rodada_eval(e, _rodada(_caso("q1"), _caso("q1")))
        )

    assert postgres_sql(postgres_isolado, "SELECT count(*) FROM eval_run") == [(0,)]


def test_apagar_a_rodada_apaga_os_casos(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)
    run_id = _com_engine(postgres_isolado, lambda e: gravar_rodada_eval(e, _rodada(_caso("q1"))))

    postgres_sql(postgres_isolado, "DELETE FROM eval_run WHERE id = :r", {"r": run_id})

    assert postgres_sql(postgres_isolado, "SELECT count(*) FROM eval_case") == [(0,)]


def test_feedback_grava_comentario_pseudonimizado(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)
    chave = SecretStr("chave-de-teste-com-pelo-menos-32-caracteres")
    feedback = FeedbackRecord(
        request_id="req-1",
        conversation_id="c" * 32,
        avaliacao="incorreta",
        comentario=f"citou o titular errado ({CPF})",
        autor="avaliador",
    )

    _com_engine(postgres_isolado, lambda e: gravar_feedback(e, feedback, chave=chave))

    ((avaliacao, comentario, autor),) = postgres_sql(
        postgres_isolado, "SELECT avaliacao, comentario, autor FROM chat_feedback"
    )
    assert (avaliacao, autor) == ("incorreta", "avaliador")
    assert "<cpf:" in comentario
    assert "529" not in comentario


def test_banco_recusa_avaliacao_e_alvo_invalidos(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)

    with pytest.raises(IntegrityError):
        postgres_sql(
            postgres_isolado,
            "INSERT INTO chat_feedback (request_id, conversation_id, avaliacao) "
            "VALUES ('r', 'c', 'talvez')",
        )
    with pytest.raises(IntegrityError):
        postgres_sql(
            postgres_isolado,
            "INSERT INTO eval_run (alvo, ambiente, golden, total, acertos, cobertura_citacao, "
            "numeros_divergentes, abstencoes_corretas, abstencoes_esperadas, "
            "abstencoes_indevidas, p50_ms, p95_ms, resumo) "
            "VALUES ('producao', 'x', 'g', 0, 0, 0, 0, 0, 0, 0, 0, 0, '{}')",
        )
