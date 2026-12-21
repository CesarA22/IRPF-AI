"""Playground Gradio em `/playground` (#15): conferir respostas do chatbot.

- Só é montado com `PLAYGROUND_USER` e `PLAYGROUND_PASSWORD` definidos, atrás de HTTP Basic
  (todo o prefixo, inclusive as rotas internas do Gradio).
- Pergunta passa pelo `ChatService` do `/v1/chat` (`app.state.chat`), nunca direto no agente:
  mesma pseudonimização de CPF, prazo total, evento final único e auditoria.
- Mostra a resposta, os estágios enquanto verifica, a trilha de verificação, a confiança, as
  citações, as consultas, latência e consumo, e exporta o relatório em markdown (#19).
"""

import asyncio
import base64
import binascii
import hmac
import tempfile
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import gradio as gr
from fastapi import FastAPI
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from irpf_ai.agents.contract import AnswerResult, DoneEvent, ErrorEvent, StatusEvent
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import mascarar_pii
from irpf_ai.playground import render

log = get_logger(__name__)

CAMINHO = "/playground"
ESTAGIOS = {
    "roteando": "Entendendo a pergunta…",
    "consultando_grafo": "Consultando o grafo…",
    "gerando": "Escrevendo a explicação…",
    "verificando": "Verificando as citações e os valores…",
    "revisando": "Revisando…",
}
EXEMPLOS = [
    "Quais tipos de ativo existem e quais contribuintes os usam?",
    "Quais são os 5 contribuintes mais complexos?",
    "Quais os 3 mais complexos por volume patrimonial?",
    "Quais documentos são exigidos para participação societária?",
    "O que falta no dossiê CT-001?",
    "Quais verificações de completude existem?",
]


class BasicAuthPlayground:
    """HTTP Basic só para o prefixo do playground; o resto da API passa direto."""

    def __init__(self, app: ASGIApp, *, prefixo: str, usuario: str, senha: str) -> None:
        self.app = app
        self.prefixo = prefixo
        self._esperado = f"{usuario}:{senha}".encode()

    def _autorizado(self, scope: Scope) -> bool:
        for nome, valor in scope.get("headers", []):
            if nome == b"authorization" and valor[:6].lower() == b"basic ":
                try:
                    recebido = base64.b64decode(valor[6:].strip(), validate=True)
                except (binascii.Error, ValueError):
                    return False
                return hmac.compare_digest(recebido, self._esperado)
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        caminho = scope.get("path", "")
        protegido = caminho == self.prefixo or caminho.startswith(self.prefixo + "/")
        if scope["type"] in ("http", "websocket") and protegido and not self._autorizado(scope):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            resposta = PlainTextResponse(
                "autenticação necessária",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="playground", charset="UTF-8"'},
            )
            await resposta(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _relatorio_em_arquivo(pergunta: str, result: AnswerResult) -> str:
    pasta = Path(tempfile.gettempdir()) / "irpf-playground"
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / f"{uuid.uuid4().hex[:8]}-{render.nomes_arquivo(['relatorio'])}"
    arquivo.write_text(render.relatorio(pergunta, result), encoding="utf-8")
    return str(arquivo)


async def responder(
    app: FastAPI, pergunta: str, historico: list[dict[str, Any]], conversa: str
) -> AsyncIterator[tuple[Any, ...]]:
    """Um turno do chat. Emite (histórico, verificação, citações, consultas, relatório, conversa)."""
    pergunta = (pergunta or "").strip()
    if not pergunta:
        yield historico, gr.skip(), gr.skip(), gr.skip(), gr.skip(), conversa
        return
    conversa = conversa or uuid.uuid4().hex
    # O original vai só para o ChatService, que pseudonimiza antes do agente. O que fica na
    # tela, no estado do Gradio e no relatório é a cópia com CPF/CNPJ mascarados (regra 4).
    exibida = mascarar_pii(pergunta)
    historico = [*historico, {"role": "user", "content": render.escapar(exibida)}]
    chat = app.state.chat
    result: AnswerResult | None = None
    async for evento in chat.stream(
        pergunta, conversation_id=conversa, request_id=f"playground-{uuid.uuid4().hex[:12]}"
    ):
        if isinstance(evento, StatusEvent):
            andamento = {"role": "assistant", "content": f"_{ESTAGIOS.get(evento.stage, '…')}_"}
            yield [*historico, andamento], gr.skip(), gr.skip(), gr.skip(), gr.skip(), conversa
        elif isinstance(evento, DoneEvent):
            result = evento.result
        elif isinstance(evento, ErrorEvent):
            # Mensagem pública do ChatService (ex.: serviço de IA sem crédito); nunca trava a tela.
            aviso = f"**Serviço indisponível no momento.** {render.escapar(evento.message)}"
            yield (
                [*historico, {"role": "assistant", "content": aviso}],
                f"**Erro:** `{evento.code}`",
                "",
                "",
                None,
                conversa,
            )
            return
    if result is None:  # o ChatService garante um final; defesa extra
        yield historico, "**Sem resposta.**", "", "", None, conversa
        return
    yield (
        [*historico, {"role": "assistant", "content": render.resposta(result)}],
        render.verificacao(result),
        render.citacoes(result),
        render.consultas(result),
        _relatorio_em_arquivo(exibida, result),
        conversa,
    )


def construir(app: FastAPI) -> gr.Blocks:
    blocos = gr.Blocks(title="IRPF-AI · Playground", analytics_enabled=False)
    with blocos:
        gr.Markdown(
            "## Playground do chatbot de verificação (PoC DIRPF)\n"
            "Respostas com fatos do grafo, citações conferidas e trilha de verificação. "
            "Na dúvida, o sistema se abstém."
        )
        conversa = gr.State("")
        with gr.Row():
            with gr.Column(scale=3):
                chat = gr.Chatbot(height=520, label="Chat", sanitize_html=True)
                with gr.Row():
                    entrada = gr.Textbox(
                        placeholder="Pergunte, por exemplo: quais tipos de ativo existem?",
                        show_label=False,
                        scale=5,
                    )
                    enviar = gr.Button("Perguntar", variant="primary", scale=1)
                gr.Examples(EXEMPLOS, inputs=entrada)
                relatorio = gr.DownloadButton("Baixar relatório (markdown)", value=None)
            with gr.Column(scale=2), gr.Tabs():
                with gr.Tab("Verificação"):
                    painel_verificacao = gr.Markdown("_Faça uma pergunta._")
                with gr.Tab("Citações"):
                    painel_citacoes = gr.Markdown()
                with gr.Tab("Consultas"):
                    painel_consultas = gr.Markdown()

        async def ao_perguntar(
            pergunta: str, historico: list[dict[str, Any]], estado: str
        ) -> AsyncIterator[tuple[Any, ...]]:
            async for saida in responder(app, pergunta, historico, estado):
                yield (*saida, "")

        saidas = [chat, painel_verificacao, painel_citacoes, painel_consultas, relatorio,
                  conversa, entrada]  # fmt: skip
        for gatilho in (entrada.submit, enviar.click):
            gatilho(ao_perguntar, inputs=[entrada, chat, conversa], outputs=saidas)
    return blocos


def _montar_gradio(app: FastAPI) -> None:
    """Monta o Gradio sem vazar event loop.

    Sem loop rodando, o Gradio cria um loop novo a cada `asyncio.Lock()`/`Event()` interno e
    nunca o fecha (`gradio.utils.safe_get_lock`). Com loop rodando (uvicorn chama a fábrica
    dentro dele), monta direto; sem loop (create_app síncrono, testes), monta dentro de um
    `asyncio.run` curto, que fecha o próprio loop. Lock e Event só se ligam ao loop no primeiro
    uso, então servem ao loop da aplicação depois.
    """

    def montar() -> None:
        # root_path: a fila do Gradio monta as URLs de arquivo (ex.: o relatório para baixar)
        # só com app.root_path. Sem ele, atrás de proxy com X-Forwarded-Host (Railway), a URL
        # sai sem /playground e dá 404.
        gr.mount_gradio_app(app, construir(app), path=CAMINHO, root_path=CAMINHO, show_error=False)

    try:
        asyncio.get_running_loop()
    except RuntimeError:

        async def no_loop() -> None:
            montar()

        asyncio.run(no_loop())
    else:
        montar()


def montar_playground(app: FastAPI, settings: Settings) -> bool:
    """Monta em `/playground` se houver usuário e senha; devolve se montou."""
    senha = settings.playground_password.get_secret_value() if settings.playground_password else ""
    if not settings.playground_user or not senha:
        log.info("playground_desligado", motivo="PLAYGROUND_USER/PLAYGROUND_PASSWORD ausentes")
        return False
    _montar_gradio(app)
    app.add_middleware(
        BasicAuthPlayground, prefixo=CAMINHO, usuario=settings.playground_user, senha=senha
    )
    log.info("playground_montado", caminho=CAMINHO)
    return True
