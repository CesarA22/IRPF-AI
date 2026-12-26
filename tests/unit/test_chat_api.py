"""Contrato SSE do `POST /v1/chat` e cancelamento quando o cliente desconecta."""

import asyncio
import itertools
import json
import re
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message

from irpf_ai.agents.contract import AGENT_EVENT_ADAPTER, AgentEvent, AnswerRequest, StatusEvent
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import ChatService, NoAudit, NoConversas, NoMemory
from irpf_ai.api.perfil_publico import ResultadoPublico, TituloPublico, VerificacaoPublica
from irpf_ai.api.routers.chat import _frames
from irpf_ai.api.sse import SSEResponse, sse_frame
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_texto
from tests.conftest import liberar_sessao

CPF = "529.982.247-25"
CPF_SEM_PONTUACAO = "52998224725"
_FRAME = re.compile(r"event: (?P<event>[a-z]+)\ndata: (?P<data>[^\n]+)")


def _eventos_sse(corpo: str) -> list[tuple[str, dict[str, Any]]]:
    frames = [f for f in corpo.split("\n\n") if f]
    saida = []
    for frame in frames:
        match = _FRAME.fullmatch(frame)
        assert match, frame
        saida.append((match["event"], json.loads(match["data"])))
    return saida


class _Gravador:
    """O stub, registrando a pergunta que chegou ao agente."""

    def __init__(self) -> None:
        self.perguntas: list[str] = []

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.perguntas.append(request.question)
        async for evento in StubAnswerAgent().answer(request):
            yield evento


@pytest.fixture
def gravador() -> _Gravador:
    return _Gravador()


@pytest.fixture
def chat_client(settings: Settings, gravador: _Gravador) -> Iterator[TestClient]:
    # Memória falsa: o resultado e a duração não dependem de um Redis local.
    with TestClient(
        liberar_sessao(
            create_app(
                settings,
                answer_agent=gravador,
                chat_memory=NoMemory(),
                chat_audit=NoAudit(),
                chat_conversas=NoConversas(),
            )
        )
    ) as client:
        yield client


def test_resposta_e_um_stream_sse_com_um_evento_final(chat_client: TestClient) -> None:
    response = chat_client.post("/v1/chat", json={"question": "quais tipos de ativo existem?"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache, no-transform"
    assert len(response.headers["x-turno-id"]) == 32
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-conversation-id"])
    eventos = _eventos_sse(response.text)
    assert [nome for nome, _ in eventos] == ["title", "status", "verification", "token", "done"]
    assert eventos[0][1]["provisional"] is True
    publicos = {"title": TituloPublico, "verification": VerificacaoPublica}  # perfil público (#162)
    for nome, dados in eventos[:-1]:
        assert dados["type"] == nome
        if nome in publicos:
            publicos[nome].model_validate(dados)
        else:
            AGENT_EVENT_ADAPTER.validate_python(dados)  # os demais vão como no contrato
    done = eventos[-1][1]["result"]
    ResultadoPublico.model_validate(done)  # o done vai no perfil público (#137)
    assert done["abstained"] is True
    assert not {"route", "latency_ms", "usage", "queries", "prompt_versions"} & done.keys()


def test_conversa_continua_com_o_mesmo_id(chat_client: TestClient) -> None:
    primeira = chat_client.post("/v1/chat", json={"question": "oi"})
    conversa = primeira.headers["x-conversation-id"]

    segunda = chat_client.post(
        "/v1/chat", json={"question": "e agora?", "conversation_id": conversa}
    )

    assert segunda.headers["x-conversation-id"] == conversa


def test_cpf_da_pergunta_chega_pseudonimizado_ao_agente(
    chat_client: TestClient, gravador: _Gravador, settings: Settings
) -> None:
    response = chat_client.post("/v1/chat", json={"question": f"documentos do {CPF}"})

    assert response.status_code == 200
    (pergunta,) = gravador.perguntas
    assert CPF not in pergunta
    assert "52998224725" not in pergunta
    assert pergunta == pseudonimizar_texto(f"documentos do {CPF}", settings.pseudonimo_key)


@pytest.mark.parametrize(
    "corpo",
    [
        {"question": "   "},
        {"question": ""},
        {"question": "oi", "conversation_id": "52998224725"},
        {"question": "oi", "conversation_id": "x" * 32},
        {"question": "oi", "extra": 1},
        # nova_conversa (#141) exige os dois ids gerados pelo cliente, no formato do servidor
        {"question": "oi", "nova_conversa": True, "turno_id": "a" * 32},
        {"question": "oi", "nova_conversa": True, "conversation_id": "a" * 32},
        {
            "question": "oi",
            "nova_conversa": True,
            "turno_id": "a" * 32,
            "conversation_id": "A" * 32,
        },
        {
            "question": "oi",
            "nova_conversa": True,
            "turno_id": "a" * 32,
            "conversation_id": "52998224725" + "a" * 21,
        },
    ],
)
def test_entrada_invalida_e_422_sem_ecoar(chat_client: TestClient, corpo: dict[str, Any]) -> None:
    response = chat_client.post("/v1/chat", json=corpo)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert "52998224725" not in response.text


def test_nova_conversa_com_o_id_do_cliente_devolve_o_mesmo_id(chat_client: TestClient) -> None:
    conversa, turno = "f1e2d3c4b5a6" * 2 + "f1e2d3c4", "e" * 32
    response = chat_client.post(
        "/v1/chat",
        json={"question": "oi", "conversation_id": conversa, "nova_conversa": True,
              "turno_id": turno},
    )  # fmt: skip

    assert response.status_code == 200
    assert (response.headers["x-conversation-id"], response.headers["x-turno-id"]) == (
        conversa,
        turno,
    )


def test_pergunta_longa_demais_e_422(settings: Settings) -> None:
    curto = settings.model_copy(update={"chat_max_question_chars": 10})
    app = liberar_sessao(
        create_app(
            curto, chat_memory=NoMemory(), chat_audit=NoAudit(), chat_conversas=NoConversas()
        )
    )
    with TestClient(app) as client:
        response = client.post("/v1/chat", json={"question": "x" * 11})
    assert response.status_code == 422


def test_frame_sse_e_uma_linha_de_dados() -> None:
    assert sse_frame("status", '{"a":1}') == b'event: status\ndata: {"a":1}\n\n'
    with pytest.raises(ValueError, match="uma linha"):
        sse_frame("status", '{"a":\n1}')


def test_openapi_documenta_o_chat(chat_client: TestClient) -> None:
    operacao = chat_client.get("/openapi.json").json()["paths"]["/v1/chat"]["post"]
    assert "text/event-stream" in operacao["responses"]["200"]["content"]


# ----------------------------------------------------------------- desconexão (ASGI)


class _Lento:
    def __init__(self) -> None:
        self.cancelado = asyncio.Event()

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield StatusEvent(stage="roteando")
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelado.set()
            raise
        yield StatusEvent(stage="gerando")


async def test_desconexao_do_cliente_cancela_o_agente() -> None:
    agente = _Lento()
    servico = ChatService(
        agente,
        sanitize=lambda texto: texto,
        memory=NoMemory(),
        audit=NoAudit(),
        timeout_s=60,
        agent_deadline_s=50,
    )
    resposta = SSEResponse(_frames(servico.stream("p", conversation_id="c" * 32, request_id="r")))
    primeiro_evento = asyncio.Event()
    enviados: list[Message] = []

    async def receive() -> Message:
        await primeiro_evento.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        enviados.append(message)
        if message.get("body"):
            primeiro_evento.set()

    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    await asyncio.wait_for(resposta(scope, receive, send), timeout=5)

    assert agente.cancelado.is_set()
    corpos = [m["body"] for m in enviados if m["type"] == "http.response.body" and m["body"]]
    assert corpos[0].startswith(b"event: title")  # o provisório sai antes do agente
    assert len(corpos) <= 2  # nada do agente depois do status


# ------------------------------------------------- revisão do Coruja no PR #43


def test_nova_conversa_troca_id_com_cara_de_documento(
    chat_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from irpf_ai.api.routers import chat as chat_router

    rejeitado = "12345678901234aaaaaaaaaaaaaaaaaa"  # 14 dígitos seguidos: parece documento
    aceito = "abcdef0123456789abcdef0123456789"
    turno = "fedcba9876543210fedcba9876543210"
    # Conversa: rejeitado, aceito. Turno (também gerado aqui): rejeitado, turno, e o mesmo
    # nas próximas perguntas.
    gerados = itertools.chain([rejeitado, aceito, rejeitado], itertools.repeat(turno))
    monkeypatch.setattr(chat_router, "_novo_id", lambda: next(gerados))

    primeira = chat_client.post("/v1/chat", json={"question": "oi"})
    assert primeira.status_code == 200
    assert primeira.headers["x-conversation-id"] == aceito
    assert primeira.headers["x-turno-id"] == turno

    segunda = chat_client.post("/v1/chat", json={"question": "e?", "conversation_id": aceito})
    assert segunda.status_code == 200
    assert segunda.headers["x-conversation-id"] == aceito


@pytest.mark.parametrize(
    "corpo",
    [
        {"question": "oi", "52998224725": "x"},
        {"question": "oi", CPF: "x"},
        {"question": "oi", "x": CPF},
    ],
)
def test_422_nao_devolve_chave_nem_valor_extra(
    chat_client: TestClient, corpo: dict[str, Any]
) -> None:
    response = chat_client.post("/v1/chat", json=corpo)

    assert response.status_code == 422
    assert "52998224725" not in response.text
    assert CPF not in response.text
    (detalhe,) = response.json()["error"]["details"]
    assert detalhe["type"] == "extra_forbidden"
    assert detalhe["loc"] == ["body", "<campo_extra>"]


def test_pergunta_com_caractere_nulo_e_422(chat_client: TestClient) -> None:
    response = chat_client.post("/v1/chat", json={"question": "documentos\x00 do titular"})

    assert response.status_code == 422
    assert "documentos" not in response.text  # sem ecoar a entrada


@pytest.mark.parametrize("turno_id", [CPF_SEM_PONTUACAO + "a" * 21, "1234567890123" + "b" * 19])
def test_turno_id_com_cara_de_documento_e_recusado(chat_client: TestClient, turno_id: str) -> None:
    resposta = chat_client.post("/v1/chat", json={"question": "oi", "turno_id": turno_id})

    assert resposta.status_code == 422
    assert CPF_SEM_PONTUACAO not in resposta.text
    assert "x-turno-id" not in resposta.headers
