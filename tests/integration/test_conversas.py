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
from tests.conftest import SESSAO_DE_TESTE, liberar_sessao
from tests.integration.conftest import migrar_com_conta, postgres_sql

pytestmark = pytest.mark.integration

CPF = "529.982.247-25"
BASE = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _conversa(settings: Settings, n: int, **campos: Any) -> str:
    conversa_id = f"{n:032x}"
    valores = {
        "id": conversa_id,
        "dono_id": SESSAO_DE_TESTE.conta_id,
        "titulo": f"Conversa {n}",
        "titulo_origem": "provisorio",
        "arquivada": False,
        "atualizada_em": BASE + timedelta(minutes=n),
    } | campos
    postgres_sql(
        settings,
        "INSERT INTO conversas (id, dono_id, titulo, titulo_origem, arquivada, criada_em, atualizada_em) "
        "VALUES (:id, :dono_id, :titulo, :titulo_origem, :arquivada, :atualizada_em, :atualizada_em)",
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
    migrar_com_conta(postgres_isolado)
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


@pytest.mark.parametrize(
    ("como_veio", "normalizado"),
    [("art. 1º", "art. 1o"), ("80 m²", "80 m2"), ("nº 12", "no 12"), ("2ª via", "2a via")],
)
@pytest.mark.parametrize("termo", ["como_veio", "normalizado"])
def test_busca_compara_as_duas_formas_dos_dois_lados(
    client: TestClient, banco: Settings, como_veio: str, normalizado: str, termo: str
) -> None:
    """#265 (regra do Maestro): o termo e o texto gravado na MESMA forma, NFKC, dos dois lados.
    O texto gravado como veio (depois do #257) e o gravado normalizado (antes dele) se acham
    pelas duas grafias do termo; o trecho sai como foi gravado."""
    depois = _conversa(banco, 1)
    _mensagem(banco, depois, f"Pelo {como_veio} da Lei 7.713, entra no informe?")
    antes = _conversa(banco, 2)
    _mensagem(banco, antes, f"Pelo {normalizado} da Lei 7.713, entra no informe?")
    pelo_titulo = _conversa(banco, 3, titulo=f"Dúvida sobre o {como_veio}")
    _conversa(banco, 4, titulo="Outra coisa")

    q = como_veio if termo == "como_veio" else normalizado
    resposta = client.get("/v1/conversas", params={"q": q})

    itens = {item["id"]: item for item in resposta.json()["itens"]}
    assert set(itens) == {depois, antes, pelo_titulo}
    assert como_veio in itens[depois]["trecho"]
    assert normalizado in itens[antes]["trecho"]


def test_busca_por_cpf_de_travessao_acha_o_pseudonimo(client: TestClient, banco: Settings) -> None:
    """O termo passa pela mesma pseudonimização da conversa gravada (#254)."""
    conversa = _conversa(banco, 1)
    _mensagem(banco, conversa, pseudonimizar_texto(f"documentos do {CPF}", banco.pseudonimo_key))

    resposta = client.get("/v1/conversas", params={"q": "529.982.247\u201425"})

    assert _ids(resposta) == [conversa]
    assert "529" not in resposta.text


def test_curinga_de_largura_total_continua_literal(client: TestClient, banco: Settings) -> None:
    """O NFKC faz do sinal de por cento de largura total (U+FF05) um "%": o termo é escapado
    DEPOIS de normalizado."""
    _conversa(banco, 1, titulo="Sem porcentagem")
    com = _conversa(banco, 2, titulo="Alíquota de 15% no ganho")

    assert _ids(client.get("/v1/conversas", params={"q": "\uff05"})) == [com]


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


async def _varrer(settings: Settings) -> Any:
    from irpf_ai.db.varredura_cpf import motor_so_leitura, varrer

    engine = motor_so_leitura(settings.database_url_async, settings.postgres_connect_args)
    try:
        return await varrer(engine)
    finally:
        await engine.dispose()


def test_varredura_so_leitura_conta_o_cpf_em_claro(banco: Settings) -> None:
    """#254, aceite 3: a varredura lê com a sessão só de leitura e acha o CPF que a regra de
    sempre deixava em claro, sem mostrar o CPF."""
    import asyncio

    conversa = _conversa(banco, 1, titulo="Sem CPF")
    _mensagem(banco, conversa, "documentos do 529.982.247\u201425?")  # gravado antes da #254
    _mensagem(banco, conversa, pseudonimizar_texto(f"documentos do {CPF}", banco.pseudonimo_key))
    postgres_sql(
        banco,
        "INSERT INTO chat_audit (evento_id, request_id, conversation_id, question, status, "
        "latency_ms) VALUES ('ev-1', 'req-1', :c, :q, 'done', 1.0)",
        {"c": conversa, "q": "o 529.982.247\u201425 consta?"},
    )
    postgres_sql(
        banco,
        "INSERT INTO compartilhamentos (token, conversa_id, snapshot) "
        "VALUES ('tok-de-teste', :c, CAST(:s AS jsonb))",
        {"c": conversa, "s": '{"mensagens": [{"conteudo": "o 529\u00b7982\u00b7247-25"}]}'},
    )

    contagens = asyncio.run(_varrer(banco))

    conteudo = contagens["mensagens.conteudo"]
    assert (conteudo.lidos, conteudo.com_cpf, conteudo.total, conteudo.estreita) == (2, 1, 1, 0)
    assert contagens["conversas.titulo"].total == 0
    assert contagens["chat_audit.question"].total == 1
    assert contagens["compartilhamentos.snapshot"].total == 1
    assert "529" not in repr(contagens)
    assert "tok-de-teste" not in repr(contagens)  # o link aparece pela conversa, nunca pelo token


def test_varredura_nao_consegue_gravar(banco: Settings) -> None:
    """A sessão da varredura é só de leitura: o Postgres recusa qualquer escrita."""
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from irpf_ai.db.varredura_cpf import motor_so_leitura

    async def tentar() -> None:
        engine = motor_so_leitura(banco.database_url_async, banco.postgres_connect_args)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("UPDATE conversas SET titulo = 'x'"))
        finally:
            await engine.dispose()

    with pytest.raises(DBAPIError, match="read-only"):
        asyncio.run(tentar())
