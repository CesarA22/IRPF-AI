import { describe, expect, it } from "vitest";
import { ID_DEMO, ID_ERRO } from "../../mocks/dados.ts";
import { CSRF_MOCK } from "../../mocks/handlers.ts";
import type { PaginaConversas } from "@/lib/api/tipos";
import { novoTurnoId } from "@/lib/chat/turno-id";
import { AGORA } from "@/test/servidor";

const CSRF = { "X-CSRF-Token": CSRF_MOCK };
const conversa = (id: string, method = "GET", headers: HeadersInit = CSRF) =>
  fetch(`/api/v1/conversas/${id}`, { method, headers });
const codigo = async (resposta: Response) =>
  ((await resposta.json()) as { error: { code: string } }).error.code;
const listadas = async () =>
  ((await (await fetch("/api/v1/conversas")).json()) as PaginaConversas).itens.map((c) => c.id);

describe("o mock de excluir uma conversa segue a API (#59)", () => {
  it("tira a conversa da lista e diz até quando dá para desfazer", async () => {
    const antes = await listadas();
    const resposta = await conversa(ID_DEMO, "DELETE");
    expect(resposta.status).toBe(200);
    expect(await resposta.json()).toEqual({
      excluida_em: AGORA.toISOString(),
      desfazer_ate: new Date(AGORA.getTime() + 30_000).toISOString(),
    });
    expect(await listadas()).toEqual(antes.filter((id) => id !== ID_DEMO));
    for (const metodo of ["GET", "DELETE"]) {
      const depois = await conversa(ID_DEMO, metodo);
      expect([depois.status, await codigo(depois)]).toEqual([404, "conversa_nao_encontrada"]);
    }
  });

  it("não recebe mais perguntas, nem o id dela serve para outra conversa", async () => {
    await conversa(ID_DEMO, "DELETE");
    for (const nova_conversa of [false, true]) {
      const corpo = {
        question: "E agora?",
        conversation_id: ID_DEMO,
        turno_id: novoTurnoId(),
        nova_conversa,
      };
      const headers = { ...CSRF, "Content-Type": "application/json" };
      const envio = await fetch("/api/v1/chat", { method: "POST", headers, body: JSON.stringify(corpo) });
      expect([envio.status, await codigo(envio)]).toEqual([404, "conversa_nao_encontrada"]);
    }
  });

  it("o link público dela sai do ar", async () => {
    const criado = await fetch(`/api/v1/conversas/${ID_ERRO}/compartilhar`, {
      method: "POST",
      headers: CSRF,
    });
    const { token } = (await criado.json()) as { token: string };
    const publico = () => fetch(`/api/v1/compartilhados/${token}`);
    expect((await publico()).status).toBe(200);
    await conversa(ID_ERRO, "DELETE");
    expect((await publico()).status).toBe(404);
  });

  it("exige o token de CSRF, e sem ele nada muda", async () => {
    const negada = await conversa(ID_DEMO, "DELETE", {});
    expect([negada.status, await codigo(negada)]).toEqual([403, "csrf_invalido"]);
    expect((await conversa(ID_DEMO)).status).toBe(200);
  });
});
