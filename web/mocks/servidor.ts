/**
 * API de mock para desenvolvimento e e2e: os mesmos handlers MSW dos testes, servidos por HTTP.
 * Fica ATRÁS do proxy do Next (API_INTERNAL_URL aponta para cá), então o caminho exercitado é
 * o de produção: navegador -> /api do Next -> API.
 *
 * Uso: node mocks/servidor.ts            (porta 8787)
 *      MOCK_PORT=8788 MOCK_AGORA=2026-12-22T17:30:00Z node mocks/servidor.ts
 *      MOCK_CHAT_INTERVALO_MS=0 node mocks/servidor.ts   (chat sem pausa entre os eventos)
 */
import { createServer } from "node:http";
import { Readable } from "node:stream";
import { getResponse } from "msw";
import { criarHandlers } from "./handlers.ts";

const porta = Number(process.env.MOCK_PORT ?? 8787);
const agoraFixo = process.env.MOCK_AGORA ? new Date(process.env.MOCK_AGORA) : null;
const handlers = criarHandlers({
  agora: () => agoraFixo ?? new Date(),
  intervaloDoChatMs: Number(process.env.MOCK_CHAT_INTERVALO_MS ?? 180),
});

const servidor = createServer(async (req, res) => {
  try {
    const comCorpo = req.method !== "GET" && req.method !== "HEAD";
    const request = new Request(`http://${req.headers.host ?? "localhost"}${req.url ?? "/"}`, {
      method: req.method,
      headers: req.headers as Record<string, string>,
      body: comCorpo ? (Readable.toWeb(req) as ReadableStream) : undefined,
      // @ts-expect-error o Node exige `duplex` para corpo em stream; o tipo do DOM não o declara
      duplex: "half",
    });
    const resposta =
      (await getResponse(handlers, request)) ??
      Response.json({ error: { code: "not_found", message: "Rota não encontrada." } }, { status: 404 });

    res.statusCode = resposta.status;
    for (const [nome, valor] of resposta.headers) {
      if (nome !== "set-cookie") res.setHeader(nome, valor);
    }
    const cookies = resposta.headers.getSetCookie();
    if (cookies.length > 0) res.setHeader("set-cookie", cookies);
    if (resposta.body) Readable.fromWeb(resposta.body as never).pipe(res);
    else res.end();
  } catch (falha) {
    console.error("[mock] falha ao responder:", falha);
    res.statusCode = 500;
    res.end();
  }
});

servidor.listen(porta, "127.0.0.1", () => {
  console.log(`[mock] API de mock em http://127.0.0.1:${porta}`);
});
