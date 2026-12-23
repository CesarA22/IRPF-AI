// @vitest-environment node
/**
 * A API de mock servida por HTTP (mocks/http.ts), como fica atrás do repasse do Next. Aqui o
 * pedido sai de verdade pela rede local: o que se confere é o que só existe nesse caminho.
 */
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { CSRF_MOCK, criarHandlers } from "../../mocks/handlers.ts";
import { servirPorHttp } from "../../mocks/http.ts";
import type { Conversa } from "@/lib/api/tipos";
import { AGORA, servidor as interceptador } from "./servidor";

const TURNO = "0a1b2c3d4e5f60718293a4b5c6d7e8f9";
const PERGUNTA = "Quais tipos de ativo existem e quais contribuintes os usam?";

// Com o interceptador do MSW ligado, o pedido nunca chegaria ao servidor HTTP. Ele volta no fim,
// porque o encerramento comum dos testes (src/test/setup.ts) o desliga de novo.
beforeAll(() => interceptador.close());
afterAll(() => interceptador.listen());

async function subir(intervaloDoChatMs: number) {
  const http = servirPorHttp(criarHandlers({ agora: () => AGORA, sessao: "sempre", intervaloDoChatMs }));
  await new Promise<void>((resolver) => http.listen(0, "127.0.0.1", resolver));
  const base = `http://127.0.0.1:${(http.address() as AddressInfo).port}`;
  return {
    perguntar: (corpo: object, signal?: AbortSignal) =>
      fetch(`${base}/v1/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_MOCK },
        body: JSON.stringify(corpo),
        signal,
      }),
    async turno(conversaId: string) {
      const conversa = (await (await fetch(`${base}/v1/conversas/${conversaId}`)).json()) as Conversa;
      return conversa.mensagens.map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));
    },
    fechar: () =>
      new Promise<void>((resolver) => {
        http.closeAllConnections();
        http.close(() => resolver());
      }),
  };
}

describe("API de mock por HTTP", () => {
  it("o cliente que fecha a conexão no meio interrompe o turno, e o reenvio responde de novo", async () => {
    const mock = await subir(20);
    try {
      const controle = new AbortController();
      const resposta = await mock.perguntar({ question: PERGUNTA, turno_id: TURNO }, controle.signal);
      const conversaId = resposta.headers.get("x-conversation-id") ?? "";
      const leitor = resposta.body?.getReader();
      // Sai logo depois do primeiro quadro (o título provisório).
      expect(new TextDecoder().decode((await leitor?.read())?.value)).toContain("event: title");
      controle.abort();
      await leitor?.read().catch(() => undefined);

      await vi.waitFor(async () => expect(await mock.turno(conversaId)).toEqual(["user:interrompida"]));
      // Mais do que o roteiro inteiro levaria: sem o cliente, o turno não termina sozinho.
      await new Promise((resolver) => setTimeout(resolver, 500));
      expect(await mock.turno(conversaId)).toEqual(["user:interrompida"]);

      const reenvio = await mock.perguntar({
        question: PERGUNTA,
        conversation_id: conversaId,
        turno_id: TURNO,
      });
      const texto = await reenvio.text();
      expect(texto).toContain("event: status");
      expect(texto).toContain("event: done");
      expect(await mock.turno(conversaId)).toEqual(["user:respondida", "assistant"]);
    } finally {
      await mock.fechar();
    }
  });

  it("entrega o stream inteiro, com os cabeçalhos do contrato", async () => {
    const mock = await subir(0);
    try {
      const resposta = await mock.perguntar({ question: PERGUNTA, turno_id: TURNO });
      expect(resposta.status).toBe(200);
      expect(resposta.headers.get("content-type")).toBe("text/event-stream; charset=utf-8");
      expect(resposta.headers.get("x-turno-id")).toBe(TURNO);
      expect((await resposta.text()).trimEnd().split("\n\n").at(-1)).toMatch(/^event: done\n/);
    } finally {
      await mock.fechar();
    }
  });
});
