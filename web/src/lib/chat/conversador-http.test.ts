// @vitest-environment node
/**
 * O Conversador contra a API de mock servida por HTTP de verdade (mocks/http.ts): o abort fecha
 * uma conexão real, e é a API de mock que percebe a saída do cliente, no tempo dela.
 */
import { QueryClient } from "@tanstack/react-query";
import type { AddressInfo } from "node:net";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK, criarHandlers } from "../../../mocks/handlers.ts";
import { servirPorHttp } from "../../../mocks/http.ts";
import { definirCsrf } from "@/lib/api/cliente";
import type { Conversa } from "@/lib/api/tipos";
import { aguardar, verificando } from "@/test/conversador";
import { AGORA, servidor as interceptador } from "@/test/servidor";
import { Conversador } from "./conversador";

const PERGUNTA = "Quais tipos de ativo existem e quais contribuintes os usam?";

// Com o interceptador do MSW ligado, o pedido nunca chegaria ao servidor HTTP.
beforeAll(() => interceptador.close());
afterAll(() => interceptador.listen());
afterEach(() => vi.unstubAllGlobals());

async function subir(intervaloDoChatMs: number) {
  const http = servirPorHttp(criarHandlers({ agora: () => AGORA, sessao: "sempre", intervaloDoChatMs }));
  await new Promise<void>((resolver) => http.listen(0, "127.0.0.1", resolver));
  const base = `http://127.0.0.1:${(http.address() as AddressInfo).port}`;
  // O cliente fala com `/api/...`, o caminho do repasse do Next. Aqui ele vai direto à API de mock.
  const fetchDeVerdade = globalThis.fetch;
  vi.stubGlobal("fetch", (entrada: RequestInfo | URL, opcoes?: RequestInit) =>
    fetchDeVerdade(`${base}${String(entrada).replace(/^\/api/, "")}`, opcoes),
  );
  definirCsrf(CSRF_MOCK);
  const esperas: number[] = [];
  const conversador = new Conversador({
    queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }),
    agora: () => AGORA,
    async esperar(ms, signal) {
      esperas.push(ms);
      await new Promise((resolver) => setTimeout(resolver, 20));
      signal.throwIfAborted();
    },
  });
  return {
    conversador,
    esperas,
    async naApi(turnoId: string): Promise<string[]> {
      const conversa = (await (await fetchDeVerdade(`${base}/v1/conversas/${ID_DEMO}`)).json()) as Conversa;
      return conversa.mensagens
        .filter((m) => m.turno_id === turnoId)
        .map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));
    },
    fechar: () =>
      new Promise<void>((resolver) => {
        http.closeAllConnections();
        http.close(() => resolver());
      }),
  };
}

const naFase = (conversador: Conversador, turnoId: string, fase: string) =>
  aguardar(() => expect(conversador.turno(turnoId)?.fase).toBe(fase), { timeout: 3000 });
const sair = (conversador: Conversador, turnoId: string) =>
  aguardar(() => expect(conversador.turno(turnoId)).toBeNull(), { timeout: 3000 });

describe("Conversador por HTTP", () => {
  it("parar fecha a conexão, a API marca o turno como interrompido, e ele não segue sozinho", async () => {
    const mock = await subir(20);
    try {
      const id = mock.conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
      await verificando(mock.conversador, id);
      mock.conversador.parar(id);
      await naFase(mock.conversador, id, "interrompida");

      await aguardar(async () => expect(await mock.naApi(id)).toEqual(["user:interrompida"]));
      await new Promise((resolver) => setTimeout(resolver, 400));
      expect(await mock.naApi(id)).toEqual(["user:interrompida"]);
      expect(mock.conversador.turno(id)).toMatchObject({ fase: "interrompida", motivo: "usuario" });
    } finally {
      await mock.fechar();
    }
  });

  it("parar e tentar de novo na mesma hora responde no mesmo turno, sem duplicar", async () => {
    const mock = await subir(20);
    try {
      const id = mock.conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
      await verificando(mock.conversador, id);
      mock.conversador.parar(id);
      await naFase(mock.conversador, id, "interrompida");
      // Sem esperar a API perceber a saída: se ela ainda achar o turno em andamento, responde 409,
      // e o Conversador espera e pede de novo.
      expect(mock.conversador.tentarDeNovo(id)).toBe(id);

      await sair(mock.conversador, id);
      expect(await mock.naApi(id)).toEqual(["user:respondida", "assistant"]);
      expect(mock.esperas.every((ms, n) => ms === [1000, 2000, 3000, 4000, 5000, 5000][n])).toBe(true);
    } finally {
      await mock.fechar();
    }
  });

  it("a API fecha a conexão no meio: uma retomada automática responde, sem duplicar", async () => {
    const mock = await subir(5);
    try {
      const id = mock.conversador.enviar(`${PERGUNTA} #queda`, ID_DEMO) ?? "";
      await sair(mock.conversador, id);
      expect(mock.esperas[0]).toBe(1000);
      expect(await mock.naApi(id)).toEqual(["user:respondida", "assistant"]);
    } finally {
      await mock.fechar();
    }
  });

  it("descartar no meio fecha a conexão e a API fica com o turno interrompido", async () => {
    const mock = await subir(20);
    try {
      const id = mock.conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
      await verificando(mock.conversador, id);
      mock.conversador.descartar(id);
      expect(mock.conversador.turno(id)).toBeNull();
      await aguardar(async () => expect(await mock.naApi(id)).toEqual(["user:interrompida"]));
    } finally {
      await mock.fechar();
    }
  });
});
