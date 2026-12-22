"""Server-Sent Events: frame no formato do protocolo e resposta que para na desconexão."""

import asyncio
from collections.abc import AsyncIterable, Mapping

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

SSE_MEDIA_TYPE = "text/event-stream"


def sse_frame(event: str, data: str) -> bytes:
    """Um evento SSE. `data` é JSON numa linha só, então um campo `data:` basta."""
    if "\n" in data or "\r" in data:
        msg = "data de SSE precisa ser uma linha só"
        raise ValueError(msg)
    return f"event: {event}\ndata: {data}\n\n".encode()


class SSEResponse(StreamingResponse):
    """Stream SSE que é cancelado quando o cliente desconecta, em qualquer versão do ASGI.

    O Starlette só escuta `http.disconnect` com ASGI spec < 2.4 (o uvicorn atual anuncia 2.3).
    Aqui a escuta é sempre feita: desconectou, o gerador é cancelado e, com ele, o agente.
    """

    media_type = SSE_MEDIA_TYPE

    def __init__(
        self,
        content: AsyncIterable[bytes],
        status_code: int = 200,  # o FastAPI lê o padrão daqui para montar o OpenAPI
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(
            content,
            status_code=status_code,
            media_type=SSE_MEDIA_TYPE,
            # Sem cache e sem buffer em proxy: cada evento sai na hora.
            # no-transform: nenhum proxy no caminho comprime (e bufferiza) o stream.
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                **(headers or {}),
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        stream = asyncio.create_task(self.stream_response(send))
        disconnect = asyncio.create_task(self.listen_for_disconnect(receive))
        try:
            await asyncio.wait({stream, disconnect}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (stream, disconnect):
                task.cancel()
            await asyncio.gather(stream, disconnect, return_exceptions=True)
            # Cancelado durante um envio, o gerador fica parado no `yield` até o coletor de
            # lixo. Fechar agora encerra a cadeia (frames -> chat -> agente) na hora.
            aclose = getattr(self.body_iterator, "aclose", None)
            if aclose is not None:
                await aclose()
        if not stream.cancelled() and (exc := stream.exception()) is not None:
            raise exc
        if self.background is not None:
            await self.background()
