"""O /v1/chat grava os turnos nas conversas (#59): Postgres real, schema exclusivo."""

import json
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
    ErrorEvent,
)
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from tests.conftest import liberar_sessao
from tests.integration.conftest import postgres_sql

pytestmark = pytest.mark.integration

CPF = "529.982.247-25"
REF = "TipoItem:01-11"


class _Agente:
    """Responde com um done citado; com `falhar`, termina em error. Conta as chamadas."""

    def __init__(self) -> None:
        self.chamadas = 0
        self.falhar = False

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.chamadas += 1
        if self.falhar:
            yield ErrorEvent(code="llm_indisponivel", message="Indisponível.")
            return
        yield DoneEvent(
            result=AnswerResult(
                answer=f"Para {CPF}: existe 1 tipo de ativo.",
                claims=[
                    ClaimOut(
                        texto="Existe 1 tipo de ativo.",
                        citacoes=[REF],
                        natureza="fato_grafo",
                        origem="codigo",
                    )
                ],
                citations=[Citation(ref=REF, label="TipoItem", status="aprovado")],
                confidence=0.9,
                agent_version="teste",
            )
        )


@pytest.fixture
def banco(postgres_isolado: Settings) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado


@pytest.fixture
def agente() -> _Agente:
    return _Agente()


@pytest.fixture
def client(banco: Settings, agente: _Agente) -> Iterator[TestClient]:
    app = create_app(banco, answer_agent=agente, chat_memory=NoMemory(), chat_audit=NoAudit())
    with TestClient(liberar_sessao(app)) as test_client:
        yield test_client


def _eventos(resposta: Any) -> list[tuple[str, dict[str, Any]]]:
    saida = []
    for frame in resposta.text.split("\n\n"):
        if frame:
            evento, dados = frame.split("\n", 1)
            saida.append((evento.removeprefix("event: "), json.loads(dados.removeprefix("data: "))))
    return saida


def test_primeiro_turno_cria_a_conversa_e_grava_as_duas_mensagens(
    client: TestClient, banco: Settings
) -> None:
    resposta = client.post("/v1/chat", json={"question": f"Quais ativos do {CPF}?"})
    conversa = resposta.headers["x-conversation-id"]

    detalhe = client.get(f"/v1/conversas/{conversa}").json()

    assert detalhe["titulo_origem"] == "provisorio"
    # Título provisório da regra do #60 (sem LLM nos testes): sem CPF e sem pseudônimo.
    assert detalhe["titulo"]
    assert CPF not in detalhe["titulo"]
    assert "<cpf:" not in detalhe["titulo"]
    user, assistant = detalhe["mensagens"]
    assert (user["papel"], user["estado"]) == ("user", "respondida")
    assert user["turno_id"] == assistant["turno_id"] == resposta.headers["x-turno-id"]
    assert assistant["afirmacoes"][0]["citacoes"] == [REF]
    assert assistant["citacoes"][0]["ref"] == REF
    assert assistant["confianca"] == 0.9
    bruto = postgres_sql(banco, "SELECT conteudo, resultado::text FROM mensagens")
    assert CPF not in repr(bruto)
    assert "52998224725" not in repr(bruto)


def test_segundo_turno_sobe_a_conversa_e_id_inexistente_e_404(
    client: TestClient, banco: Settings
) -> None:
    primeira = client.post("/v1/chat", json={"question": "primeira"})
    conversa = primeira.headers["x-conversation-id"]
    antes = client.get(f"/v1/conversas/{conversa}").json()["atualizada_em"]

    client.post("/v1/chat", json={"question": "segunda", "conversation_id": conversa})

    detalhe = client.get(f"/v1/conversas/{conversa}").json()
    assert [m["conteudo"] for m in detalhe["mensagens"] if m["papel"] == "user"] == [
        "primeira",
        "segunda",
    ]
    assert detalhe["atualizada_em"] > antes
    inexistente = client.post("/v1/chat", json={"question": "x", "conversation_id": "a" * 32})
    assert inexistente.status_code == 404
    assert inexistente.json()["error"]["code"] == "conversa_nao_encontrada"


def test_reenvio_do_mesmo_turno_reemite_sem_chamar_o_agente(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    turno = "b" * 32
    primeira = client.post("/v1/chat", json={"question": "oi", "turno_id": turno})
    conversa = primeira.headers["x-conversation-id"]

    reenvio = client.post(
        "/v1/chat", json={"question": "oi", "conversation_id": conversa, "turno_id": turno}
    )

    assert agente.chamadas == 1
    assert [nome for nome, _ in _eventos(reenvio)] == ["citations", "verification", "token", "done"]
    assert _eventos(reenvio)[-1][1]["result"]["claims"][0]["citacoes"] == [REF]
    assert postgres_sql(banco, "SELECT count(*) FROM mensagens") == [(2,)]


def test_turno_com_erro_roda_de_novo_no_reenvio(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    turno = "c" * 32
    agente.falhar = True
    primeira = client.post("/v1/chat", json={"question": "oi", "turno_id": turno})
    conversa = primeira.headers["x-conversation-id"]
    user = client.get(f"/v1/conversas/{conversa}").json()["mensagens"][0]
    assert (user["estado"], user["erro_codigo"]) == ("erro", "llm_indisponivel")

    agente.falhar = False
    client.post("/v1/chat", json={"question": "oi", "conversation_id": conversa, "turno_id": turno})

    mensagens = client.get(f"/v1/conversas/{conversa}").json()["mensagens"]
    assert [(m["papel"], m["estado"]) for m in mensagens] == [
        ("user", "respondida"),
        ("assistant", None),
    ]
    assert agente.chamadas == 2


def test_turno_pendente_da_409_e_vencido_e_retomado(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    primeira = client.post("/v1/chat", json={"question": "abre a conversa"})
    conversa = primeira.headers["x-conversation-id"]
    turno = "d" * 32
    postgres_sql(
        banco,
        "INSERT INTO mensagens (conversa_id, turno_id, papel, conteudo, estado) "
        "VALUES (:c, :t, 'user', 'em curso', 'pendente')",
        {"c": conversa, "t": turno},
    )
    corpo = {"question": "em curso", "conversation_id": conversa, "turno_id": turno}

    em_andamento = client.post("/v1/chat", json=corpo)
    assert em_andamento.status_code == 409
    assert em_andamento.json()["error"]["code"] == "turno_em_andamento"

    postgres_sql(
        banco,
        "UPDATE mensagens SET criada_em = now() - interval '1 hour' WHERE turno_id = :t",
        {"t": turno},
    )
    retomado = client.post("/v1/chat", json=corpo)
    assert retomado.status_code == 200
    assert _eventos(retomado)[-1][0] == "done"


class _Titulador:
    def provisorio(self, pergunta: str) -> Any:
        from irpf_ai.agents.titulo import Titulo

        return Titulo(texto="Pergunta sobre ativos", provisorio=True, origem="regra")

    async def gerar(self, perguntas: Any, atual: Any) -> Any:
        from irpf_ai.agents.titulo import Titulo

        return Titulo(texto="Ativos do titular", provisorio=False, origem="llm")


def test_titulo_automatico_e_gravado_e_manual_nao_e_sobrescrito(
    banco: Settings, agente: _Agente
) -> None:
    app = create_app(
        banco,
        answer_agent=agente,
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
        chat_titulador=_Titulador(),
    )
    with TestClient(liberar_sessao(app)) as client:
        resposta = client.post("/v1/chat", json={"question": "quais ativos?"})
        conversa = resposta.headers["x-conversation-id"]
        titulos = [d for nome, d in _eventos(resposta) if nome == "title"]
        assert titulos[0] == {
            "type": "title",
            "title": "Pergunta sobre ativos",
            "provisional": True,
            "source": "regra",
        }
        # O definitivo pode ficar pronto só depois do done: aí é gravado em segundo plano e o
        # cliente o vê ao reler a conversa (como o web faz depois de cada done).
        limite = time.monotonic() + 5
        titulo = client.get(f"/v1/conversas/{conversa}").json()["titulo"]
        while titulo != "Ativos do titular" and time.monotonic() < limite:
            time.sleep(0.05)
            titulo = client.get(f"/v1/conversas/{conversa}").json()["titulo"]
        assert titulo == "Ativos do titular"

        client.patch(f"/v1/conversas/{conversa}", json={"titulo": "Meu título"})
        for pergunta in ("segunda", "terceira"):  # o 3º turno reavalia, mas manual fica
            client.post("/v1/chat", json={"question": pergunta, "conversation_id": conversa})
        detalhe = client.get(f"/v1/conversas/{conversa}").json()

    assert (detalhe["titulo"], detalhe["titulo_origem"]) == ("Meu título", "manual")
