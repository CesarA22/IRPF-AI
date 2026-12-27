"""Migrações do Postgres e auditoria do chat contra um Postgres real, num schema exclusivo."""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
)
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import ChatOutcome, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from irpf_ai.db.audit import PostgresChatAudit
from tests.conftest import liberar_sessao
from tests.integration.conftest import migrar_com_conta, postgres_sql

pytestmark = pytest.mark.integration

CPF = "529.982.247-25"
CNPJ_REF = "PessoaJuridica:11222333000181"


def _esperar_linhas(settings: Settings, consulta: str, params: dict[str, Any], n: int) -> list[Any]:
    limite = time.monotonic() + 5  # a auditoria é gravada em segundo plano
    linhas = postgres_sql(settings, consulta, params)
    while len(linhas) < n and time.monotonic() < limite:
        time.sleep(0.05)
        linhas = postgres_sql(settings, consulta, params)
    return linhas


def test_upgrade_cria_a_tabela_e_e_idempotente(postgres_isolado: Settings) -> None:
    assert asyncio.run(migrate.current_revision(postgres_isolado)) is None

    migrate.upgrade(postgres_isolado)
    migrate.upgrade(postgres_isolado)

    head = migrate.head_revision(postgres_isolado)
    assert head is not None
    assert asyncio.run(migrate.current_revision(postgres_isolado)) == head
    assert postgres_sql(postgres_isolado, "SELECT count(*) FROM chat_audit") == [(0,)]


def test_status_so_le(postgres_isolado: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(migrate, "get_settings", lambda: postgres_isolado)

    assert migrate.main(["--status"]) == 0

    criadas = postgres_sql(
        postgres_isolado, "SELECT to_regclass('alembic_version'), to_regclass('chat_audit')"
    )
    assert criadas == [(None, None)]


def _outcome(request_id: str, evento_id: str) -> ChatOutcome:
    return ChatOutcome(
        request_id=request_id,
        conversation_id="c" * 32,
        question="documentos do <cpf:abc>",
        status="timeout",
        error_code="tempo_esgotado",
        result=None,
        latency_ms=12.0,
        evento_id=evento_id,
    )


def test_gravar_e_idempotente_pelo_evento(postgres_isolado: Settings) -> None:
    migrar_com_conta(postgres_isolado)

    async def gravar() -> None:
        engine = create_async_engine(
            postgres_isolado.database_url_async, connect_args=postgres_isolado.postgres_connect_args
        )
        try:
            auditoria = PostgresChatAudit(engine, sanitize=lambda texto: texto)
            await auditoria.record(_outcome("req-1", "evento-1"))
            await auditoria.record(_outcome("req-1", "evento-1"))  # o mesmo evento: uma linha
            await auditoria.record(_outcome("req-1", "evento-2"))  # o mesmo X-Request-ID: outra
        finally:
            await engine.dispose()

    asyncio.run(gravar())

    linhas = postgres_sql(postgres_isolado, "SELECT evento_id FROM chat_audit ORDER BY evento_id")
    assert linhas == [("evento-1",), ("evento-2",)]


class _AgenteSujo:
    """Devolve CPF numa chave aninhada de props e U+0000 no texto: nada disso pode quebrar
    nem vazar na auditoria."""

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield DoneEvent(
            result=AnswerResult(
                answer="Resposta com nulo \x00 no meio.",
                claims=[
                    ClaimOut(
                        texto="Fato \x00 citado.",
                        citacoes=[CNPJ_REF],
                        natureza="fato_grafo",
                        origem="codigo",
                    )
                ],
                citations=[
                    Citation(
                        ref=CNPJ_REF,
                        label="PessoaJuridica",
                        props={"dependentes": [{f"titular {CPF}": "x\x00y"}]},
                    )
                ],
                confidence=1.0,
                agent_version="sujo-0",
            )
        )


def test_chat_grava_a_auditoria_sem_cpf_e_sem_caractere_nulo(postgres_isolado: Settings) -> None:
    migrar_com_conta(postgres_isolado)

    with TestClient(
        liberar_sessao(
            create_app(postgres_isolado, answer_agent=_AgenteSujo(), chat_memory=NoMemory())
        )
    ) as client:
        response = client.post("/v1/chat", json={"question": f"documentos do {CPF}"})
        assert response.status_code == 200
        request_id = response.headers["x-request-id"]
        linhas = _esperar_linhas(
            postgres_isolado,
            "SELECT question, status, answer, result::text FROM chat_audit WHERE request_id = :r",
            {"r": request_id},
            1,
        )

    assert linhas, "a auditoria não foi gravada"
    pergunta, status, resposta, resultado = linhas[0]
    assert status == "done"
    assert pergunta.startswith("documentos do <cpf:")
    linha_inteira = f"{pergunta}{resposta}{resultado}"
    assert CPF not in linha_inteira
    assert "52998224725" not in linha_inteira
    assert "\x00" not in linha_inteira
    assert CNPJ_REF in resultado  # a rastreabilidade por CNPJ continua


def test_mesmo_x_request_id_em_duas_perguntas_gera_duas_linhas(postgres_isolado: Settings) -> None:
    migrar_com_conta(postgres_isolado)

    with TestClient(
        liberar_sessao(
            create_app(postgres_isolado, answer_agent=StubAnswerAgent(), chat_memory=NoMemory())
        )
    ) as client:
        for pergunta in ("primeira", "segunda"):
            resposta = client.post(
                "/v1/chat", json={"question": pergunta}, headers={"X-Request-ID": "req-repetido"}
            )
            assert resposta.status_code == 200
        linhas = _esperar_linhas(
            postgres_isolado,
            # As gravações são assíncronas: a ordem de chegada não é garantida.
            "SELECT question FROM chat_audit WHERE request_id = 'req-repetido' ORDER BY question",
            {},
            2,
        )

    assert linhas == [("primeira",), ("segunda",)]
