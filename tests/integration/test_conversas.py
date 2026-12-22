"""`/v1/conversas` contra um Postgres real (schema exclusivo), pela API com sessão liberada."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.db import migrate
from tests.conftest import liberar_sessao
from tests.integration.conftest import postgres_sql

pytestmark = pytest.mark.integration

CPF = "529.982.247-25"
BASE = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _conversa(settings: Settings, n: int, **campos: Any) -> str:
    conversa_id = f"{n:032x}"
    valores = {
        "id": conversa_id,
        "titulo": f"Conversa {n}",
        "titulo_origem": "provisorio",
        "arquivada": False,
        "atualizada_em": BASE + timedelta(minutes=n),
    } | campos
    postgres_sql(
        settings,
        "INSERT INTO conversas (id, titulo, titulo_origem, arquivada, criada_em, atualizada_em) "
        "VALUES (:id, :titulo, :titulo_origem, :arquivada, :atualizada_em, :atualizada_em)",
        valores,
    )
    return conversa_id


def _mensagem(settings: Settings, conversa_id: str, conteudo: str, papel: str = "user") -> None:
    postgres_sql(
        settings,
        "INSERT INTO mensagens (conversa_id, turno_id, papel, conteudo, estado) "
        "VALUES (:c, :t, :p, :x, :e)",
        {
            "c": conversa_id,
            "t": f"turno-{abs(hash(conteudo))}",
            "p": papel,
            "x": conteudo,
            "e": "respondida" if papel == "user" else None,
        },
    )


@pytest.fixture
def banco(postgres_isolado: Settings) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado


@pytest.fixture
def client(banco: Settings) -> Iterator[TestClient]:
    app = create_app(
        banco, answer_agent=StubAnswerAgent(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )
    with TestClient(liberar_sessao(app)) as test_client:
        yield test_client


def _ids(resposta: Any) -> list[str]:
    return [item["id"] for item in resposta.json()["itens"]]


def test_lista_da_mais_recente_e_pagina_por_cursor(client: TestClient, banco: Settings) -> None:
    ids = [_conversa(banco, n) for n in range(1, 6)]

    primeira = client.get("/v1/conversas", params={"limite": 2})
    cursor = primeira.json()["proximo_cursor"]
    segunda = client.get("/v1/conversas", params={"limite": 2, "cursor": cursor})
    terceira = client.get(
        "/v1/conversas", params={"limite": 2, "cursor": segunda.json()["proximo_cursor"]}
    )

    assert _ids(primeira) + _ids(segunda) + _ids(terceira) == ids[::-1]
    assert terceira.json()["proximo_cursor"] is None
    assert primeira.json()["itens"][0]["atualizada_em"].endswith("Z")


def test_cursor_invalido_e_422(client: TestClient) -> None:
    resposta = client.get("/v1/conversas", params={"cursor": "lixo"})
    assert resposta.status_code == 422
    assert resposta.json()["error"]["code"] == "cursor_invalido"


def test_busca_no_titulo_e_no_conteudo_com_trecho(client: TestClient, banco: Settings) -> None:
    por_titulo = _conversa(banco, 1, titulo="Venda do apartamento")
    por_conteudo = _conversa(banco, 2)
    _mensagem(banco, por_conteudo, "Quais documentos para a venda de imóvel no exterior em 2025?")
    _conversa(banco, 3, titulo="Outra coisa")

    resposta = client.get("/v1/conversas", params={"q": "VENDA"})

    itens = {item["id"]: item for item in resposta.json()["itens"]}
    assert set(itens) == {por_titulo, por_conteudo}
    assert itens[por_titulo]["trecho"] is None
    assert "venda de imóvel" in itens[por_conteudo]["trecho"]


def test_busca_por_cpf_acha_o_pseudonimo_gravado(client: TestClient, banco: Settings) -> None:
    conversa = _conversa(banco, 1)
    _mensagem(banco, conversa, pseudonimizar_texto(f"documentos do {CPF}", banco.pseudonimo_key))

    resposta = client.get("/v1/conversas", params={"q": CPF})

    assert _ids(resposta) == [conversa]
    assert CPF not in resposta.text


def test_curinga_do_like_e_literal(client: TestClient, banco: Settings) -> None:
    _conversa(banco, 1, titulo="Sem porcentagem")
    com = _conversa(banco, 2, titulo="Alíquota de 15% no ganho")

    assert _ids(client.get("/v1/conversas", params={"q": "%"})) == [com]


def test_arquivar_filtra_e_nao_reordena(client: TestClient, banco: Settings) -> None:
    conversa = _conversa(banco, 1)
    antes = client.get(f"/v1/conversas/{conversa}").json()["atualizada_em"]

    arquivada = client.patch(f"/v1/conversas/{conversa}", json={"arquivada": True})

    assert arquivada.json()["arquivada"] is True
    assert arquivada.json()["atualizada_em"] == antes
    assert _ids(client.get("/v1/conversas")) == []
    assert _ids(client.get("/v1/conversas", params={"arquivadas": True})) == [conversa]


def test_renomear_vira_manual_e_pseudonimiza(client: TestClient, banco: Settings) -> None:
    conversa = _conversa(banco, 1)

    resposta = client.patch(f"/v1/conversas/{conversa}", json={"titulo": f"IR do titular {CPF}"})

    assert resposta.status_code == 200
    assert resposta.json()["titulo_origem"] == "manual"
    assert CPF not in resposta.json()["titulo"]
    assert "<cpf:" in resposta.json()["titulo"]


@pytest.mark.parametrize("corpo", [{}, {"titulo": "   "}, {"titulo": "x", "extra": 1}])
def test_patch_invalido_e_422(client: TestClient, banco: Settings, corpo: dict[str, Any]) -> None:
    conversa = _conversa(banco, 1)
    assert client.patch(f"/v1/conversas/{conversa}", json=corpo).status_code == 422


def test_obter_traz_mensagens_e_404_para_inexistente(client: TestClient, banco: Settings) -> None:
    conversa = _conversa(banco, 1)
    _mensagem(banco, conversa, "pergunta")
    _mensagem(banco, conversa, "resposta", papel="assistant")

    detalhe = client.get(f"/v1/conversas/{conversa}").json()

    assert [m["papel"] for m in detalhe["mensagens"]] == ["user", "assistant"]
    assert detalhe["mensagens"][0]["estado"] == "respondida"
    assert detalhe["compartilhamento"] is None
    inexistente = client.get(f"/v1/conversas/{'f' * 32}")
    assert inexistente.status_code == 404
    assert inexistente.json()["error"]["code"] == "conversa_nao_encontrada"


def test_excluir_e_desfazer_dentro_da_janela(client: TestClient, banco: Settings) -> None:
    conversa = _conversa(banco, 1)

    exclusao = client.delete(f"/v1/conversas/{conversa}").json()

    desfazer = datetime.fromisoformat(exclusao["desfazer_ate"])
    excluida = datetime.fromisoformat(exclusao["excluida_em"])
    assert desfazer - excluida == timedelta(seconds=30)
    assert _ids(client.get("/v1/conversas")) == []
    assert client.get(f"/v1/conversas/{conversa}").status_code == 404
    assert client.post(f"/v1/conversas/{conversa}/restaurar").json()["id"] == conversa
    assert _ids(client.get("/v1/conversas")) == [conversa]


def test_depois_da_janela_nao_desfaz_e_a_listagem_apaga(
    client: TestClient, banco: Settings
) -> None:
    conversa = _conversa(banco, 1)
    _mensagem(banco, conversa, "pergunta")
    client.delete(f"/v1/conversas/{conversa}")
    postgres_sql(
        banco,
        "UPDATE conversas SET excluida_em = now() - interval '31 seconds' WHERE id = :c",
        {"c": conversa},
    )

    assert client.post(f"/v1/conversas/{conversa}/restaurar").status_code == 404
    client.get("/v1/conversas")
    assert postgres_sql(banco, "SELECT count(*) FROM conversas") == [(0,)]
    assert postgres_sql(banco, "SELECT count(*) FROM mensagens") == [(0,)]


def test_checks_da_0003_sem_prefixo_dobrado(banco: Settings) -> None:
    nomes = postgres_sql(
        banco,
        "SELECT c.conname FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE n.nspname = current_schema() AND c.contype = 'c' "
        "AND t.relname IN ('conversas', 'mensagens', 'compartilhamentos') ORDER BY 1",
    )
    assert nomes == [
        ("ck_conversas_titulo_origem_valida",),
        ("ck_mensagens_estado_valido",),
        ("ck_mensagens_papel_valido",),
    ]
