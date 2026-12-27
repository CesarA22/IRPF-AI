"""Alvos do runner: o /v1/chat de um deploy (http) ou a app em processo com respostas gravadas.

Os dois falam com o `/v1/chat` por HTTP e leem o SSE do mesmo jeito. O `offline` troca o
servidor por um `TestClient` e o agente por um que REPRODUZ respostas reais gravadas de um deploy
(`--gravar-respostas`). Ele nunca lê o gabarito: mudar só o esperado faz o caso falhar.
"""

import json
import re
import secrets
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from evals.avaliar import Execucao
from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    DoneEvent,
    ErrorEvent,
    StatusEvent,
)
from irpf_ai.agents.interno import sem_texto_interno
from irpf_ai.agents.titulo import TituladorAgente
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoConversas, NoMemory
from irpf_ai.api.perfil_publico import EVALS_TOKEN_HEADER
from irpf_ai.api.routers.chat import CONVERSATION_HEADER
from irpf_ai.api.session import (
    COOKIE_SESSAO,
    CSRF_HEADER,
    Sessao,
    exigir_sessao,
    exigir_sessao_com_csrf,
)
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_texto

ERRO_PERFIL_PUBLICO = "done sem o perfil completo (EVALS_TOKEN)"


class Alvo(Protocol):
    def perguntar(self, pergunta: str) -> Execucao: ...


def ler_sse(corpo: str) -> list[dict[str, Any]]:
    return [json.loads(linha[len("data: ") :]) for linha in corpo.splitlines()
            if linha.startswith("data: ")]  # fmt: skip


def execucao_de(resposta: httpx.Response, latencia_ms: float) -> Execucao:
    request_id = resposta.headers.get("x-request-id")
    if resposta.status_code != 200:
        return Execucao(
            None, latencia_ms, erro=f"HTTP {resposta.status_code}", request_id=request_id
        )
    eventos = ler_sse(resposta.text)
    if not eventos:
        return Execucao(None, latencia_ms, erro="stream vazio", request_id=request_id)
    final = eventos[-1]
    if final.get("type") == "done":
        try:
            resultado = AnswerResult.model_validate(final["result"])
        except ValidationError:
            # O perfil público (#137) não traz consultas, custo nem versões: sem o EVALS_TOKEN
            # do ambiente, ou com outro, cada caso é erro do alvo, nunca uma resposta pela metade.
            return Execucao(None, latencia_ms, erro=ERRO_PERFIL_PUBLICO, request_id=request_id)
        return Execucao(resultado, latencia_ms, request_id=request_id)
    return Execucao(None, latencia_ms, erro=str(final.get("code", final.get("type"))),
                    request_id=request_id)  # fmt: skip


class AlvoHttp:
    """POST no /v1/chat, medindo o tempo ponta a ponta. Pode gravar as respostas."""

    def __init__(self, cliente: httpx.Client) -> None:
        self.cliente = cliente
        self.gravadas: dict[str, Any] = {}
        self.conversas: list[str] = []  # criadas pelos evals (uma por pergunta), para excluir

    def perguntar(self, pergunta: str) -> Execucao:
        inicio = time.perf_counter()
        resposta = self.cliente.post("/v1/chat", json={"question": pergunta})
        conversa = resposta.headers.get(CONVERSATION_HEADER)
        if conversa and conversa not in self.conversas:
            self.conversas.append(conversa)
        execucao = execucao_de(resposta, round((time.perf_counter() - inicio) * 1000, 1))
        if execucao.result is not None:
            self.gravadas[pergunta] = execucao.result.model_dump(mode="json")
        return execucao


_NOME_DE_AMBIENTE = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def nome_de_ambiente(nome: str) -> str:
    """Só um nome simples (ex.: development). Endereço, domínio ou caminho é recusado: o
    arquivo gravado é versionado num repo público."""
    if not _NOME_DE_AMBIENTE.fullmatch(nome):
        msg = "ambiente deve ser um nome simples (ex.: development), nunca um endereço"
        raise ValueError(msg)
    return nome


TIMEOUT_LIMPEZA_S = 5.0


def excluir_conversas(cliente: httpx.Client, conversas: Sequence[str]) -> tuple[int, int]:
    """Exclui as conversas que os evals criaram, para não poluir a lista do usuário (#82).

    Devolve (excluídas, não excluídas). Deploy sem a API de conversas responde 404/405: nada a
    limpar ali. Os ids não são impressos nem gravados. A limpeza nunca derruba a rodada: erro de
    rede (timeout, conexão) para na primeira ocorrência e o resto conta como não excluído.
    """
    excluidas = 0
    anterior, cliente.timeout = cliente.timeout, TIMEOUT_LIMPEZA_S  # type: ignore[assignment]
    try:
        for conversa in conversas:
            try:
                resposta = cliente.delete(f"/v1/conversas/{conversa}")
            except httpx.RequestError:
                break
            if resposta.status_code in (200, 204):
                excluidas += 1
    finally:
        cliente.timeout = anterior
    return excluidas, len(conversas) - excluidas


def gravar_respostas(gravadas: Mapping[str, Any], arquivo: Path, *, origem: str) -> None:
    """Grava as respostas reais; `origem` é só o nome do ambiente. O arquivo é versionado num repo
    público: o texto do escritório não vai (#200)."""
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    respostas = {pergunta: sem_texto_interno(r) for pergunta, r in gravadas.items()}
    dados = {"origem": nome_de_ambiente(origem), "respostas": respostas}
    texto = json.dumps(dados, ensure_ascii=False, indent=1) + "\n"
    arquivo.write_text(texto, encoding="utf-8", newline="\n")


class AgenteGravado:
    """Reproduz respostas reais gravadas, achadas pela pergunta como ela chega ao agente.

    As gravações são indexadas pela pergunta JÁ pseudonimizada com o mesmo `sanitize` do
    ChatService offline, como o agente real a recebe (o caso do CPF acha a resposta gravada).
    Pergunta sem gravação é ERRO DO ALVO (evento `error`), nunca abstenção: um registro ausente
    não pode passar como "abstenção correta" (revisão do Lince no #93).
    """

    def __init__(
        self, respostas: Mapping[str, Any], *, sanitize: Callable[[str], str] = lambda t: t
    ) -> None:
        self.respostas = {sanitize(pergunta): r for pergunta, r in respostas.items()}

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield StatusEvent(stage="roteando")
        gravada = self.respostas.get(request.question)
        if gravada is None:
            yield ErrorEvent(code="sem_gravacao", message="Pergunta sem resposta gravada.")
            return
        yield DoneEvent(result=AnswerResult.model_validate(gravada))


def carregar_respostas(arquivo: Path) -> dict[str, Any]:
    dados = json.loads(arquivo.read_text(encoding="utf-8"))
    respostas: dict[str, Any] = dados["respostas"]
    return respostas


# Sessão fixa da app EM PROCESSO do modo offline (não há login nem Redis ali). Nunca vale para
# o alvo http, que entra de verdade no /v1/sessao.
SESSAO_OFFLINE = Sessao(
    usuario="evals-offline",
    csrf_token="csrf-offline",  # noqa: S106 (fixa e sem valor fora do processo)
    token="offline",  # noqa: S106
    conta_id="0" * 32,
    nome="Evals",
    papel="admin",
)


def cliente_offline(respostas: Mapping[str, Any], settings: Settings) -> TestClient:
    """App real (SSE, ChatService, pseudonimização), agente que reproduz, sem memória, sem
    auditoria no Postgres e com a sessão liberada. O token dos evals é gerado aqui e vale só
    nesta app: o `done` vem completo, como no alvo http com o EVALS_TOKEN do ambiente."""
    token = secrets.token_hex(32)
    settings = settings.model_copy(update={"evals_token": SecretStr(token)})
    app = create_app(
        settings,
        answer_agent=AgenteGravado(
            respostas, sanitize=lambda t: pseudonimizar_texto(t, settings.pseudonimo_key)
        ),
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
        chat_conversas=NoConversas(),  # sem Postgres: as conversas (#59) não são gravadas
        # Título só pela regra: o offline nunca chama o LLM, nem com OPENAI_* no ambiente.
        chat_titulador=TituladorAgente(None),
    )
    app.dependency_overrides[exigir_sessao] = lambda: SESSAO_OFFLINE
    app.dependency_overrides[exigir_sessao_com_csrf] = lambda: SESSAO_OFFLINE
    return TestClient(app, headers={EVALS_TOKEN_HEADER: token})


def _codigo_de_erro(resposta: httpx.Response) -> str:
    """`error.code` estável da API (#59), sem copiar a mensagem nem o corpo inteiro."""
    try:
        codigo = resposta.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return "sem código"
    return codigo if isinstance(codigo, str) and codigo.isidentifier() else "sem código"


def entrar(cliente: httpx.Client, usuario: str, senha: str) -> None:
    """Login no /v1/sessao (#59): guarda o cookie de sessão e o token CSRF no cliente.

    A credencial só passa por aqui, em memória: nunca é gravada, impressa nem logada. O cookie
    vem com `Secure`; de dentro do container o alvo é `http://127.0.0.1`, onde o cookie jar não
    o reenviaria, então ele segue explícito, só neste cliente.
    """
    resposta = cliente.post("/v1/sessao", json={"usuario": usuario, "senha": senha})
    if resposta.status_code != 200:
        codigo = _codigo_de_erro(resposta)  # estável: credenciais_invalidas, muitas_tentativas...
        msg = f"login recusado no /v1/sessao (HTTP {resposta.status_code}, {codigo})"
        raise SystemExit(msg)
    token = resposta.cookies.get(COOKIE_SESSAO)
    if not token:
        raise SystemExit("o /v1/sessao não devolveu o cookie de sessão")
    cliente.cookies.clear()
    cliente.cookies.set(COOKIE_SESSAO, token)
    cliente.headers[CSRF_HEADER] = resposta.json()["csrf_token"]
