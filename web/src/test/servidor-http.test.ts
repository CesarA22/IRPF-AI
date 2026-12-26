// @vitest-environment node
/**
 * A API de mock servida por HTTP (mocks/http.ts), como fica atrás do repasse do Next. Aqui o
 * pedido sai de verdade pela rede local: o que se confere é o que só existe nesse caminho.
 */
import type { AddressInfo } from "node:net";
import { http as rota, type RequestHandler } from "msw";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { ID_DEMO } from "../../mocks/dados.ts";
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

async function subir(intervaloDoChatMs: number, antes: RequestHandler[] = []) {
  const http = servirPorHttp([
    ...antes,
    ...criarHandlers({ agora: () => AGORA, sessao: "sempre", intervaloDoChatMs }),
  ]);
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
    /** As mensagens da conversa ou, com `turnoId`, só as daquele turno. */
    async turno(conversaId: string, turnoId?: string) {
      const conversa = (await (await fetch(`${base}/v1/conversas/${conversaId}`)).json()) as Conversa;
      return conversa.mensagens
        .filter((m) => turnoId === undefined || m.turno_id === turnoId)
        .map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));
    },
    /** Resolve quando o servidor vê fechar a conexão do próximo pedido que chegar. */
    conexaoFechada: () =>
      new Promise<void>((resolver) => {
        http.once("request", (_pedido, resposta) => resposta.once("close", () => resolver()));
      }),
    fechar: () =>
      new Promise<void>((resolver) => {
        http.closeAllConnections();
        http.close(() => resolver());
      }),
  };
}

describe("API de mock por HTTP", () => {
  it("o cliente que fecha a conexão antes de a resposta começar interrompe o turno, e o reenvio responde", async () => {
    // O pedido chega inteiro, e o cliente desiste enquanto a API ainda não respondeu nada. Quando
    // a resposta fica pronta, a conexão já fechou: não há stream sendo enviado para o fechamento
    // cancelar, e sem o servidor cancelar o corpo o turno ficaria pendente para sempre.
    let naPorta = (): void => undefined;
    let soltar = (): void => undefined;
    const chegou = new Promise<void>((resolver) => (naPorta = resolver));
    const solta = new Promise<void>((resolver) => (soltar = resolver));
    const porta = rota.post(
      "*/v1/chat",
      async ({ request }) => {
        await request.clone().json(); // o pedido chegou inteiro
        naPorta();
        await solta;
        return undefined; // segue para o handler do mock
      },
      { once: true },
    );
    const mock = await subir(0, [porta]);
    try {
      const pedido = { question: PERGUNTA, conversation_id: ID_DEMO, turno_id: TURNO };
      const fechou = mock.conexaoFechada();
      const controle = new AbortController();
      const primeiro = mock.perguntar(pedido, controle.signal);
      await chegou;
      controle.abort();
      await expect(primeiro).rejects.toMatchObject({ name: "AbortError" });
      await fechou;
      soltar();

      await vi.waitFor(async () => expect(await mock.turno(ID_DEMO, TURNO)).toEqual(["user:interrompida"]));
      const reenvio = await mock.perguntar(pedido);
      expect(reenvio.status).toBe(200);
      expect(await reenvio.text()).toContain("event: done");
      expect(await mock.turno(ID_DEMO, TURNO)).toEqual(["user:respondida", "assistant"]);
    } finally {
      await mock.fechar();
    }
  });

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
