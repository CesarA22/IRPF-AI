import { describe, expect, it } from "vitest";
import { ID_COMPARTILHADA, ID_DEMO, ID_ERRO, TOKEN_COMPARTILHADO } from "../../mocks/dados.ts";
import { CSRF_MOCK } from "../../mocks/handlers.ts";
import type { Compartilhado, Conversa, PaginaConversas } from "@/lib/api/tipos";
import { novoTurnoId } from "@/lib/chat/turno-id";
import { AGORA, handlers, servidor } from "@/test/servidor";

const CSRF = { "X-CSRF-Token": CSRF_MOCK };
const FORMATO_DO_TOKEN = /^[A-Za-z0-9_-]{43}$/;

const compartilhar = (id: string, headers: HeadersInit = CSRF) =>
  fetch(`/api/v1/conversas/${id}/compartilhar`, { method: "POST", headers });
const revogar = (id: string, headers: HeadersInit = CSRF) =>
  fetch(`/api/v1/conversas/${id}/compartilhar`, { method: "DELETE", headers });
const publico = (token: string) => fetch(`/api/v1/compartilhados/${token}`);
const conversa = async (id: string) => (await (await fetch(`/api/v1/conversas/${id}`)).json()) as Conversa;

async function linkNovo(id: string): Promise<{ token: string; criado_em: string }> {
  const resposta = await compartilhar(id);
  expect(resposta.status).toBe(200);
  return (await resposta.json()) as { token: string; criado_em: string };
}

/** Uma pergunta respondida na conversa, do começo ao fim do stream. */
async function perguntar(id: string, pergunta: string): Promise<void> {
  const resposta = await fetch("/api/v1/chat", {
    method: "POST",
    headers: { ...CSRF, "Content-Type": "application/json" },
    body: JSON.stringify({ question: pergunta, conversation_id: id, turno_id: novoTurnoId() }),
  });
  expect(resposta.status).toBe(200);
  expect(await resposta.text()).toContain("event: done");
}

describe("o mock de compartilhar e revogar segue a API (#59)", () => {
  it("criar devolve o token e a data; repetir devolve o mesmo link", async () => {
    const link = await linkNovo(ID_DEMO);
    expect(Object.keys(link).sort()).toEqual(["criado_em", "token"]);
    expect(link.token).toMatch(FORMATO_DO_TOKEN);
    expect(link.criado_em).toBe(AGORA.toISOString());
    expect(await linkNovo(ID_DEMO)).toEqual(link);

    // A conversa passa a trazer o link, e a lista diz que ela está compartilhada (sem o token).
    const lida = await conversa(ID_DEMO);
    expect(lida.compartilhamento).toEqual(link);
    expect(lida.compartilhada).toBe(true);
    const lista = (await (await fetch("/api/v1/conversas")).json()) as PaginaConversas;
    const naLista = lista.itens.find((c) => c.id === ID_DEMO);
    expect(naLista?.compartilhada).toBe(true);
    expect(naLista).not.toHaveProperty("compartilhamento");
    expect(JSON.stringify(lista)).not.toContain(link.token);
  });

  it("o link mostra o retrato público da conversa, sem nada interno", async () => {
    const link = await linkNovo(ID_DEMO);
    const resposta = await publico(link.token);
    expect(resposta.status).toBe(200);
    expect(resposta.headers.get("cache-control")).toBe("no-store");
    const retrato = (await resposta.json()) as Compartilhado;
    expect(retrato.titulo).toBe("Tipos de ativo por contribuinte");
    expect(retrato.compartilhado_em).toBe(link.criado_em);
    expect(retrato.mensagens.map((m) => [m.papel, m.resumida])).toEqual([
      ["user", true],
      ["assistant", false],
    ]);
    expect(retrato.mensagens[0]?.conteudo).toBe("Pergunta sobre tipos, ativo, contribuintes");
    expect(JSON.stringify(retrato)).not.toMatch(/turno_id|request_id|verificacao|afirmacoes|confianca/);
  });

  it("o retrato fica congelado: o que entra depois na conversa não aparece no link", async () => {
    const link = await linkNovo(ID_DEMO);
    const antes = await (await publico(link.token)).text();
    await perguntar(ID_DEMO, "E quais contribuintes têm imóvel?");
    expect((await conversa(ID_DEMO)).mensagens).toHaveLength(4);
    expect(await (await publico(link.token)).text()).toBe(antes);
    // O link continua o mesmo: para mostrar o que há de novo, é revogar e criar outro.
    expect(await linkNovo(ID_DEMO)).toEqual(link);
  });

  it("a pergunta que ficou sem resposta não entra no retrato", async () => {
    const link = await linkNovo(ID_ERRO);
    const retrato = (await (await publico(link.token)).json()) as Compartilhado;
    expect(retrato.mensagens).toEqual([]);
  });

  it("revogar: o link deixa de abrir na hora, com o 404 de um link que nunca existiu", async () => {
    const link = await linkNovo(ID_DEMO);
    expect((await publico(link.token)).status).toBe(200);

    const resposta = await revogar(ID_DEMO);
    expect(resposta.status).toBe(204);
    expect(await resposta.text()).toBe("");

    const revogado = await publico(link.token);
    const desconhecido = await publico(link.token.replace(/.$/, (c) => (c === "A" ? "B" : "A")));
    expect(revogado.status).toBe(404);
    expect(await revogado.text()).toBe(await desconhecido.text());
    const lida = await conversa(ID_DEMO);
    expect(lida.compartilhamento).toBeNull();
    expect(lida.compartilhada).toBe(false);
    // Revogar de novo, ou revogar o que nunca teve link, não é erro.
    expect((await revogar(ID_DEMO)).status).toBe(204);
    expect((await revogar(ID_ERRO)).status).toBe(204);
  });

  it("compartilhar de novo cria outro endereço, e o antigo continua sem abrir", async () => {
    const primeiro = await linkNovo(ID_DEMO);
    await revogar(ID_DEMO);
    const segundo = await linkNovo(ID_DEMO);
    expect(segundo.token).toMatch(FORMATO_DO_TOKEN);
    expect(segundo.token).not.toBe(primeiro.token);
    expect((await publico(primeiro.token)).status).toBe(404);
    expect((await publico(segundo.token)).status).toBe(200);
  });

  it("o link da conversa de exemplo também é devolvido e revogado", async () => {
    expect((await linkNovo(ID_COMPARTILHADA)).token).toBe(TOKEN_COMPARTILHADO);
    expect((await revogar(ID_COMPARTILHADA)).status).toBe(204);
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(404);
    expect((await conversa(ID_COMPARTILHADA)).compartilhamento).toBeNull();
    expect((await linkNovo(ID_COMPARTILHADA)).token).not.toBe(TOKEN_COMPARTILHADO);
  });

  it.each([
    ["criar", compartilhar],
    ["revogar", revogar],
  ])("%s pede o token de CSRF, e a conversa precisa existir", async (_nome, chamar) => {
    await linkNovo(ID_COMPARTILHADA);
    const semCsrf = await chamar(ID_COMPARTILHADA, {});
    expect(semCsrf.status).toBe(403);
    expect(await semCsrf.json()).toMatchObject({ error: { code: "csrf_invalido" } });
    const semCsrfSemLink = await chamar(ID_DEMO, {});
    expect(semCsrfSemLink.status).toBe(403);

    const inexistente = await chamar("0".repeat(32));
    expect(inexistente.status).toBe(404);
    expect(await inexistente.json()).toMatchObject({ error: { code: "conversa_nao_encontrada" } });

    // Nada mudou com os pedidos recusados: quem tinha link continua com ele, quem não tinha, sem.
    expect((await conversa(ID_COMPARTILHADA)).compartilhamento?.token).toBe(TOKEN_COMPARTILHADO);
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(200);
    expect((await conversa(ID_DEMO)).compartilhamento).toBeNull();
  });

  it.each([
    ["criar", compartilhar],
    ["revogar", revogar],
  ])("%s pede sessão antes de qualquer outra coisa", async (_nome, chamar) => {
    servidor.use(...handlers("cookie"));
    for (const headers of [CSRF, {}]) {
      const semSessao = await chamar(ID_COMPARTILHADA, headers);
      expect(semSessao.status).toBe(401);
      expect(await semSessao.json()).toMatchObject({ error: { code: "sessao_necessaria" } });
    }
    // O link de exemplo segue no ar: o pedido sem sessão não revogou nada.
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(200);
  });
});
