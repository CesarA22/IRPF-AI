"""Contas no Postgres real (#201): bootstrap, login, troca de senha, versão e auditoria."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.api.bootstrap import bootstrap_admin
from irpf_ai.core.config import Settings
from irpf_ai.core.senha import gerar_hash
from irpf_ai.db import migrate
from irpf_ai.db.contas import Conta, PostgresContas
from irpf_ai.db.engine import create_db_engine
from irpf_ai.db.models import auditoria_contas, usuarios

pytestmark = pytest.mark.integration

LOGIN, SENHA, NOVA = "escritorio", "senha-de-teste-forte", "girafa azul no telhado 47"


@pytest.fixture
def config(postgres_isolado: Settings) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={"app_user": LOGIN, "app_password": SecretStr(SENHA)})


@pytest.fixture
async def engine(config: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_db_engine(config)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _conta(contas: PostgresContas) -> Conta:
    conta = await contas.por_login(LOGIN)
    assert conta is not None
    return conta


async def _eventos(engine: AsyncEngine) -> list[tuple[str, bool, Any]]:
    async with engine.connect() as conn:
        linhas = await conn.execute(select(auditoria_contas).order_by(auditoria_contas.c.id))
        return [(r.evento, r.ator_id is None, r.campos) for r in linhas]


async def test_bootstrap_concorrente_cria_um_admin_so(
    engine: AsyncEngine, config: Settings
) -> None:
    contas = PostgresContas(engine)

    resultados = await asyncio.gather(*(bootstrap_admin(contas, config) for _ in range(3)))

    assert sorted(resultados) == ["criado", "ja_ha_admin", "ja_ha_admin"]
    conta = await _conta(contas)
    assert (conta.papel, conta.ativa, conta.troca_de_senha_obrigatoria) == ("admin", True, False)
    assert await _eventos(engine) == [("usuario_criado", True, None)]


async def test_bootstrap_reativa_sem_tocar_na_senha(engine: AsyncEngine, config: Settings) -> None:
    contas = PostgresContas(engine)
    await bootstrap_admin(contas, config)
    antes = await _conta(contas)
    async with engine.begin() as conn:
        await conn.execute(update(usuarios).values(ativa=False, papel="usuario"))

    assert await bootstrap_admin(contas, config) == "reativado"

    depois = await _conta(contas)
    assert (depois.papel, depois.ativa, depois.senha_hash) == ("admin", True, antes.senha_hash)
    assert depois.versao_sessao == antes.versao_sessao + 1
    assert (await _eventos(engine))[1:] == [
        ("usuario_alterado", True, ["papel", "ativa"]),
        ("sessoes_invalidadas", True, None),
    ]


async def test_troca_grava_uma_vez_e_a_concorrente_perde(
    engine: AsyncEngine, config: Settings
) -> None:
    contas = PostgresContas(engine)
    await bootstrap_admin(contas, config)
    async with engine.begin() as conn:
        await conn.execute(
            update(usuarios).values(
                troca_de_senha_obrigatoria=True,
                senha_temporaria_expira_em=text("now() + interval '1 hour'"),
            )
        )
    conta = await _conta(contas)
    assert conta.temporaria_vencida is False
    novo = gerar_hash(NOVA)

    trocas = await asyncio.gather(*(contas.trocar_senha(conta, novo_hash=novo) for _ in range(3)))

    (nova,) = [t for t in trocas if t is not None]
    assert nova == await _conta(contas)
    assert (nova.senha_hash, nova.versao_sessao) == (novo, conta.versao_sessao + 1)
    assert (nova.troca_de_senha_obrigatoria, nova.temporaria_vencida) == (False, False)
    # O rehash de um login começado antes da troca não desfaz a senha nova.
    await contas.registrar_login(conta, novo_hash="hash-antigo")
    assert (await _conta(contas)).senha_hash == novo


async def test_temporaria_que_vence_durante_a_troca_nao_grava_nada(
    engine: AsyncEngine, config: Settings
) -> None:
    """Rodada 1 do Lince no #315: o prazo vale na escrita, pelo relógio do banco."""
    contas = PostgresContas(engine)
    await bootstrap_admin(contas, config)
    lida = await _conta(contas)  # lida ainda vigente
    async with engine.begin() as conn:
        await conn.execute(
            update(usuarios).values(
                troca_de_senha_obrigatoria=True,
                senha_temporaria_expira_em=text("now() - interval '1 second'"),
            )
        )

    assert await contas.trocar_senha(lida, novo_hash="novo") is None

    depois = await _conta(contas)
    assert (depois.senha_hash, depois.versao_sessao) == (lida.senha_hash, lida.versao_sessao)
    assert depois.temporaria_vencida is True
    assert await _eventos(engine) == [("usuario_criado", True, None)]


def test_login_troca_e_saida_pela_api(config: Settings) -> None:
    from fastapi.testclient import TestClient

    from irpf_ai.agents.stub import StubAnswerAgent
    from irpf_ai.api.app import create_app
    from irpf_ai.api.chat_service import NoAudit, NoMemory
    from tests.integration.conftest import postgres_sql

    app = create_app(
        config, answer_agent=StubAnswerAgent(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )
    peer = (f"teste-{uuid.uuid4().hex}", 50000)  # o limite de falhas é por peer
    with TestClient(app, base_url="https://testserver", client=peer) as client:
        entrou = client.post("/v1/sessao", json={"usuario": "Escritorio", "senha": SENHA})
        assert entrou.status_code == 200, entrou.text
        trocou = client.post(
            "/v1/sessao/senha",
            json={"senha_atual": SENHA, "senha_nova": NOVA},
            headers={"X-CSRF-Token": entrou.json()["csrf_token"]},
        )
        assert trocou.status_code == 200, trocou.text
        assert client.get("/v1/sessao").json() == trocou.json()
        csrf = {"X-CSRF-Token": trocou.json()["csrf_token"]}
        assert client.delete("/v1/sessao", headers=csrf).status_code == 204
        assert client.post("/v1/sessao", json={"usuario": LOGIN, "senha": SENHA}).status_code == 401
        assert client.post("/v1/sessao", json={"usuario": LOGIN, "senha": NOVA}).status_code == 200

    eventos = [
        e for (e,) in postgres_sql(config, "SELECT evento FROM auditoria_contas ORDER BY id")
    ]
    assert eventos == ["usuario_criado", "login", "senha_trocada", "sessoes_invalidadas", "logout",
                       "login_falhou", "login"]  # fmt: skip
