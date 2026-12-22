import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { servidor } from "@/test/servidor";
import { ErroApi, api, definirCsrf, lerSessao, sessaoExpirou } from "./cliente";

describe("api", () => {
  it("chama pelo proxy /api e devolve o JSON", async () => {
    let url = "";
    servidor.use(
      http.get("*/v1/conversas", ({ request }) => {
        url = request.url;
        return HttpResponse.json({ itens: [], proximo_cursor: null });
      }),
    );
    await expect(api("/v1/conversas?limite=1")).resolves.toEqual({ itens: [], proximo_cursor: null });
    expect(new URL(url).pathname).toBe("/api/v1/conversas");
  });

  it("manda o token de CSRF nas mutações e não nas leituras", async () => {
    const vistos: Record<string, string | null> = {};
    servidor.use(
      http.all("*/v1/conversas/x", ({ request }) => {
        vistos[request.method] = request.headers.get("x-csrf-token");
        return new HttpResponse(null, { status: 204 });
      }),
    );
    definirCsrf("tok");
    await api("/v1/conversas/x");
    await api("/v1/conversas/x", { method: "PATCH", corpo: { titulo: "a" } });
    await api("/v1/conversas/x", { method: "DELETE" });
    expect(vistos).toEqual({ GET: null, PATCH: "tok", DELETE: "tok" });
  });

  it("em csrf_invalido, renova o token pela sessão e repete uma vez", async () => {
    const tokens: (string | null)[] = [];
    servidor.use(
      http.delete("*/v1/conversas/x", ({ request }) => {
        const token = request.headers.get("x-csrf-token");
        tokens.push(token);
        return token === CSRF_MOCK
          ? new HttpResponse(null, { status: 204 })
          : HttpResponse.json({ error: { code: "csrf_invalido", message: "x" } }, { status: 403 });
      }),
    );
    await expect(api("/v1/conversas/x", { method: "DELETE" })).resolves.toBeUndefined();
    expect(tokens).toEqual([null, CSRF_MOCK]);
  });

  it("não repete quando o 403 é de outro motivo", async () => {
    let chamadas = 0;
    servidor.use(
      http.delete("*/v1/conversas/x", () => {
        chamadas += 1;
        return HttpResponse.json({ error: { code: "proibido", message: "x" } }, { status: 403 });
      }),
    );
    await expect(api("/v1/conversas/x", { method: "DELETE" })).rejects.toMatchObject({ codigo: "proibido" });
    expect(chamadas).toBe(1);
  });

  it("converte o erro da API em ErroApi com código, request_id e Retry-After", async () => {
    servidor.use(
      http.post("*/v1/sessao", () =>
        HttpResponse.json(
          { error: { code: "muitas_tentativas", message: "Aguarde.", request_id: "req-9" } },
          { status: 429, headers: { "Retry-After": "30" } },
        ),
      ),
    );
    const erro = await api("/v1/sessao", { method: "POST", corpo: {} }).catch((e: unknown) => e);
    expect(erro).toBeInstanceOf(ErroApi);
    expect(erro).toMatchObject({
      status: 429,
      codigo: "muitas_tentativas",
      message: "Aguarde.",
      requestId: "req-9",
      tentarEmSegundos: 30,
    });
  });

  it("usa código genérico quando o corpo do erro não é JSON", async () => {
    servidor.use(http.get("*/v1/conversas", () => new HttpResponse("<html>", { status: 502 })));
    await expect(api("/v1/conversas")).rejects.toMatchObject({ status: 502, codigo: "http_502" });
  });
});

describe("sessão", () => {
  it("lerSessao guarda o token para as próximas mutações", async () => {
    let token: string | null = null;
    servidor.use(
      http.delete("*/v1/conversas/x", ({ request }) => {
        token = request.headers.get("x-csrf-token");
        return new HttpResponse(null, { status: 204 });
      }),
    );
    await expect(lerSessao()).resolves.toMatchObject({ usuario: "consultor" });
    await api("/v1/conversas/x", { method: "DELETE" });
    expect(token).toBe(CSRF_MOCK);
  });

  it("reconhece a sessão expirada só no 401 sessao_necessaria", () => {
    expect(sessaoExpirou(new ErroApi(401, "sessao_necessaria", "x"))).toBe(true);
    expect(sessaoExpirou(new ErroApi(401, "credenciais_invalidas", "x"))).toBe(false);
    expect(sessaoExpirou(new ErroApi(403, "csrf_invalido", "x"))).toBe(false);
    expect(sessaoExpirou(new Error("rede"))).toBe(false);
  });
});
