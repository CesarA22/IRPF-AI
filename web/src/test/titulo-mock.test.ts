import { describe, expect, it } from "vitest";
import { CSRF_MOCK } from "../../mocks/handlers.ts";
import type { Conversa, PaginaConversas } from "@/lib/api/tipos";
import { novoTurnoId } from "@/lib/chat/turno-id";
import { handlers, servidor } from "@/test/servidor";

/** O título que fica na lista quando a primeira pergunta termina em erro, sem o definitivo. */
async function tituloDepoisDoErro(pergunta: string): Promise<string | undefined> {
  const resposta = await fetch("/api/v1/chat", {
    method: "POST",
    headers: { "X-CSRF-Token": CSRF_MOCK, "Content-Type": "application/json" },
    body: JSON.stringify({ question: `${pergunta} #llm_indisponivel`, turno_id: novoTurnoId() }),
  });
  expect(await resposta.text()).toContain("event: error");
  const lista = (await (await fetch("/api/v1/conversas")).json()) as PaginaConversas;
  return lista.itens.find((c) => c.id === resposta.headers.get("X-Conversation-ID"))?.titulo;
}

describe("o nome que a pessoa dá durante a primeira resposta", () => {
  /** Lê o stream inteiro e chama `aoEvento` a cada pedaço que chega. */
  async function lerEventos(resposta: Response, aoEvento: (texto: string) => Promise<void>): Promise<string> {
    const leitor = resposta.body!.pipeThrough(new TextDecoderStream()).getReader();
    let tudo = "";
    for (;;) {
      const { done, value = "" } = await leitor.read();
      if (done) return tudo;
      tudo += value;
      await aoEvento(value);
    }
  }

  it("fica: o título gerado nem sai no stream, como na API", async () => {
    servidor.resetHandlers(...handlers("sempre", { intervaloDoChatMs: 5 }));
    const headers = { "X-CSRF-Token": CSRF_MOCK, "Content-Type": "application/json" };
    const resposta = await fetch("/api/v1/chat", {
      method: "POST",
      headers,
      body: JSON.stringify({ question: "Quais tipos de ativo existem?", turno_id: novoTurnoId() }),
    });
    const caminho = `/api/v1/conversas/${resposta.headers.get("X-Conversation-ID")}`;
    const eventos = await lerEventos(resposta, async (texto) => {
      if (!texto.includes("event: title")) return;
      const corpo = JSON.stringify({ titulo: "Nome da pessoa" });
      expect((await fetch(caminho, { method: "PATCH", headers, body: corpo })).status).toBe(200);
    });
    expect(eventos.match(/event: title/g)).toHaveLength(1);
    expect(eventos).toContain("event: done");
    const conversa = (await (await fetch(caminho)).json()) as Conversa;
    expect(conversa).toMatchObject({ titulo: "Nome da pessoa", titulo_origem: "manual" });
    expect(conversa.mensagens.map((m) => m.papel)).toEqual(["user", "assistant"]);
  });
});

describe("o título de regra do mock (#60)", () => {
  // CPF de teste, com dígitos verificadores válidos. O mock guarda o pseudônimo no lugar dele.
  it.each([
    ["529.982.247-25 tem pendências?", "tem pendências? #llm_indisponivel"],
    [
      "Quais documentos faltam para 529.982.247-25 declarar o imóvel?",
      "Quais documentos faltam para declarar o imóvel?...",
    ],
  ])("nem um pedaço do pseudônimo de CPF entra nele: %s", async (pergunta, titulo) => {
    expect(await tituloDepoisDoErro(pergunta)).toBe(titulo);
  });
});
