import { describe, expect, it } from "vitest";
import { ID_COMPARTILHADA, ID_DEMO, TOKEN_COMPARTILHADO } from "../../mocks/dados.ts";
import { CSRF_MOCK } from "../../mocks/handlers.ts";
import type { Compartilhado, Conversa, ConversaResumo, PaginaConversas } from "@/lib/api/tipos";
import { handlers, servidor } from "@/test/servidor";

const CSRF = { "X-CSRF-Token": CSRF_MOCK };

const editar = (
  corpo: unknown,
  { id = ID_DEMO, headers = CSRF }: { id?: string; headers?: HeadersInit } = {},
) => fetch(`/api/v1/conversas/${id}`, { method: "PATCH", headers, body: JSON.stringify(corpo) });
const conversa = async (id: string) => (await (await fetch(`/api/v1/conversas/${id}`)).json()) as Conversa;
const lista = async (busca = "") =>
  ((await (await fetch(`/api/v1/conversas?limite=100${busca}`)).json()) as PaginaConversas).itens;

describe("o mock de renomear e arquivar segue a API (#59)", () => {
  it("o nome novo vale na conversa e na lista, como manual, sem mudar a ordem", async () => {
    const antes = await lista();
    const resposta = await editar({ titulo: "  Ativos por titular  " });
    expect(resposta.status).toBe(200);
    const resumo = (await resposta.json()) as ConversaResumo;
    const original = antes.find((c) => c.id === ID_DEMO)!;
    expect(resumo).toEqual({ ...original, titulo: "Ativos por titular", titulo_origem: "manual" });
    expect(await lista()).toEqual(antes.map((c) => (c.id === ID_DEMO ? resumo : c)));
    expect(await conversa(ID_DEMO)).toMatchObject(resumo);
  });

  it("o CPF do nome vira o pseudônimo antes de ser gravado", async () => {
    const { titulo } = (await (await editar({ titulo: "Dossiê 529.982.247-25" })).json()) as ConversaResumo;
    expect(titulo).toMatch(/^Dossiê <cpf:[0-9a-f]{64}>$/);
  });

  it("arquivar muda a conversa de lista e não mexe no nome", async () => {
    const { titulo, titulo_origem } = await conversa(ID_DEMO);
    expect(await (await editar({ arquivada: true })).json()).toMatchObject({
      titulo,
      titulo_origem,
      arquivada: true,
    });
    const tem = async (busca?: string) => (await lista(busca)).some((c) => c.id === ID_DEMO);
    expect([await tem(), await tem("&arquivadas=true")]).toEqual([false, true]);
    await editar({ arquivada: false });
    expect([await tem(), await tem("&arquivadas=true")]).toEqual([true, false]);
  });

  it("o link público segue com o nome de quando foi criado", async () => {
    const publico = async () =>
      ((await (await fetch(`/api/v1/compartilhados/${TOKEN_COMPARTILHADO}`)).json()) as Compartilhado).titulo;
    const antes = await publico();
    expect((await editar({ titulo: "Outro nome" }, { id: ID_COMPARTILHADA })).status).toBe(200);
    expect(await publico()).toBe(antes);
  });

  // A lista completa foi comparada com o `AtualizarConversa` da API: aqui, um caso de cada regra.
  it.each([
    ["sem campo", {}],
    ["os dois nulos", { titulo: null, arquivada: null }],
    ["nome vazio", { titulo: "" }],
    ["nome em branco", { titulo: "   " }],
    ["nome acima de 120 caracteres", { titulo: "a".repeat(121) }],
    ["nome com caractere nulo", { titulo: "a\u0000b" }],
    ["nome que não é texto", { titulo: 1 }],
    ["arquivada que não é booleano", { arquivada: "sim" }],
    ["campo a mais", { titulo: "Nome", titulo_origem: "automatico" }],
    ["corpo que não é objeto", ["titulo"]],
  ])("recusa com 422: %s", async (_, corpo) => {
    const antes = await conversa(ID_DEMO);
    expect((await editar(corpo)).status).toBe(422);
    expect(await conversa(ID_DEMO)).toEqual(antes);
  });

  it("120 caracteres contam como na API, e não em unidades UTF-16", async () => {
    expect((await editar({ titulo: "😀".repeat(120) })).status).toBe(200);
  });

  it.each([
    ["GET", ""],
    ["PATCH", ""],
    ["DELETE", ""],
    ["POST", "/restaurar"],
    ["POST", "/compartilhar"],
    ["DELETE", "/compartilhar"],
  ])("id fora do formato é 422, e não 404: %s %s", async (method, resto) => {
    const body = method === "PATCH" ? JSON.stringify({ titulo: "Nome" }) : undefined;
    const chamar = (id: string, headers: HeadersInit = CSRF) =>
      fetch(`/api/v1/conversas/${id}${resto}`, { method, headers, body });
    for (const id of ["invalida", ID_DEMO.toUpperCase(), `${ID_DEMO}0`, ID_DEMO.slice(1)])
      expect((await chamar(id)).status, id).toBe(422);
    expect((await chamar("0".repeat(32))).status).toBe(404);
    if (method !== "GET") expect((await chamar("invalida", {})).status).toBe(403);
    servidor.resetHandlers(...handlers("cookie"));
    expect((await chamar("invalida")).status).toBe(401);
  });

  it("exige sessão e CSRF antes de olhar o corpo, e responde 404 para o que não existe", async () => {
    expect((await editar({}, { headers: {} })).status).toBe(403);
    expect((await editar({ titulo: "Nome" }, { id: "f".repeat(8).padEnd(32, "a") })).status).toBe(404);
    servidor.resetHandlers(...handlers("cookie"));
    expect((await editar({})).status).toBe(401);
  });
});
