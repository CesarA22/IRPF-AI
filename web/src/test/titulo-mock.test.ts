import { describe, expect, it } from "vitest";
import { CSRF_MOCK } from "../../mocks/handlers.ts";
import type { PaginaConversas } from "@/lib/api/tipos";
import { novoTurnoId } from "@/lib/chat/turno-id";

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
