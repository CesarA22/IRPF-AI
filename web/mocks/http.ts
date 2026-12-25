/**
 * Serve handlers MSW por HTTP de verdade. É o que põe a API de mock atrás do repasse do Next
 * (mocks/servidor.ts), e o que os testes usam para conferir o que só existe nesse caminho.
 */
import { createServer, type Server } from "node:http";
import { Readable, pipeline } from "node:stream";
import { getResponse, type RequestHandler } from "msw";

export function servirPorHttp(handlers: RequestHandler[]): Server {
  return createServer(async (req, res) => {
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

      // O cliente fechou a conexão enquanto o handler trabalhava: não há a quem responder, e o
      // `pipeline` nem chegaria a ser instalado (ele recusa um destino já fechado). O corpo é
      // cancelado aqui, para o handler ficar sabendo que o cliente saiu, como fica no meio da resposta.
      if (res.destroyed || res.writableEnded) {
        await resposta.body?.cancel();
        return;
      }

      res.statusCode = resposta.status;
      for (const [nome, valor] of resposta.headers) {
        if (nome !== "set-cookie") res.setHeader(nome, valor);
      }
      const cookies = resposta.headers.getSetCookie();
      if (cookies.length > 0) res.setHeader("set-cookie", cookies);
      if (resposta.body) {
        // `pipeline`, e não `pipe`: quando o cliente fecha antes do fim (parar, queda de rede), a
        // origem é cancelada, e o handler fica sabendo que o cliente saiu, como a API fica.
        pipeline(Readable.fromWeb(resposta.body as never), res, () => undefined);
      } else res.end();
    } catch (falha) {
      console.error("[mock] falha ao responder:", falha);
      res.statusCode = 500;
      res.end();
    }
  });
}
