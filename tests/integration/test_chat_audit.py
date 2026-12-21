"""Migrações do Postgres e auditoria do chat contra um Postgres real."""

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import create_async_engine

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import ChatOutcome
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from irpf_ai.db.audit import PostgresChatAudit

pytestmark = pytest.mark.integration


def _sql(settings: Settings, consulta: str, params: dict[str, Any] | None = None) -> list[Row[Any]]:
    async def rodar() -> list[Row[Any]]:
        engine = create_async_engine(settings.database_url_async)
        try:
            async with engine.begin() as conn:
                resultado = await conn.execute(text(consulta), params or {})
                return list(resultado.all()) if resultado.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(rodar())


@pytest.fixture
def banco_limpo(integration_settings: Settings) -> Iterator[Settings]:
    _sql(integration_settings, "DROP TABLE IF EXISTS chat_audit, alembic_version")
    yield integration_settings
    _sql(integration_settings, "DROP TABLE IF EXISTS chat_audit, alembic_version")


def test_upgrade_cria_a_tabela_e_e_idempotente(banco_limpo: Settings) -> None:
    assert asyncio.run(migrate.current_revision(banco_limpo)) is None

    migrate.upgrade(banco_limpo)
    migrate.upgrade(banco_limpo)

    head = migrate.head_revision(banco_limpo)
    assert head is not None
    assert asyncio.run(migrate.current_revision(banco_limpo)) == head
    assert _sql(banco_limpo, "SELECT count(*) FROM chat_audit")[0][0] == 0


def test_status_so_le(banco_limpo: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(migrate, "get_settings", lambda: banco_limpo)

    assert migrate.main(["--status"]) == 0

    criadas = _sql(banco_limpo, "SELECT to_regclass('alembic_version'), to_regclass('chat_audit')")
    assert [tuple(linha) for linha in criadas] == [(None, None)]


def _outcome(request_id: str) -> ChatOutcome:
    return ChatOutcome(
        request_id=request_id,
        conversation_id="c" * 32,
        question="documentos do <cpf:abc>",
        status="timeout",
        error_code="tempo_esgotado",
        result=None,
        latency_ms=12.0,
    )


def test_gravar_e_idempotente_por_request_id(banco_limpo: Settings) -> None:
    migrate.upgrade(banco_limpo)

    async def gravar() -> None:
        engine = create_async_engine(banco_limpo.database_url_async)
        try:
            auditoria = PostgresChatAudit(engine, sanitize=lambda texto: texto)
            await auditoria.record(_outcome("req-1"))
            await auditoria.record(_outcome("req-1"))  # repetição não duplica nem falha
        finally:
            await engine.dispose()

    asyncio.run(gravar())

    linhas = _sql(banco_limpo, "SELECT status, error_code FROM chat_audit")
    assert [tuple(linha) for linha in linhas] == [("timeout", "tempo_esgotado")]


def test_chat_grava_a_auditoria_com_a_pergunta_sanitizada(banco_limpo: Settings) -> None:
    migrate.upgrade(banco_limpo)

    # O teste é da auditoria: o stub torna o resultado determinístico (o padrão é o agente real).
    with TestClient(create_app(banco_limpo, answer_agent=StubAnswerAgent())) as client:
        response = client.post("/v1/chat", json={"question": "documentos do 529.982.247-25"})
        assert response.status_code == 200
        request_id = response.headers["x-request-id"]

        consulta = (
            "SELECT question, status, abstained, result FROM chat_audit WHERE request_id = :r"
        )
        limite = time.monotonic() + 5  # a auditoria é gravada em segundo plano
        linhas = _sql(banco_limpo, consulta, {"r": request_id})
        while not linhas and time.monotonic() < limite:
            time.sleep(0.05)
            linhas = _sql(banco_limpo, consulta, {"r": request_id})

    assert linhas, "a auditoria não foi gravada a tempo"
    pergunta, status, abstido, resultado = linhas[0]
    assert pergunta.startswith("documentos do <cpf:")
    assert "529" not in pergunta
    assert (status, abstido) == ("done", True)
    assert resultado["agent_version"] == "stub-0"
