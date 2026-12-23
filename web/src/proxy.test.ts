// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";
import { proxy } from "./proxy";

const pedir = (caminho: string, cookie?: string) =>
  proxy(new NextRequest(`https://web.test${caminho}`, { headers: cookie ? { cookie } : {} }));

const nonceDe = (politica: string | null) => /'nonce-([^']+)'/.exec(politica ?? "")?.[1];

describe("proxy", () => {
  it("sem cookie de sessão, leva ao login; rota pública e sessão passam", () => {
    expect(pedir("/").headers.get("location")).toBe("https://web.test/login");
    expect(pedir("/login").headers.get("location")).toBeNull();
    expect(pedir("/", "irpf_sessao=abc").headers.get("location")).toBeNull();
  });

  it("toda resposta sai com a política de conteúdo, inclusive o redirecionamento", () => {
    for (const resposta of [
      pedir("/login"),
      pedir("/"),
      pedir("/c/token-qualquer"),
      pedir("/", "irpf_sessao=abc"),
    ]) {
      const politica = resposta.headers.get("content-security-policy");
      expect(politica).toContain("frame-ancestors 'none'");
      expect(nonceDe(politica)).toBeTruthy();
    }
  });

  it("cada requisição tem o seu nonce", () => {
    const um = nonceDe(pedir("/login").headers.get("content-security-policy"));
    const outro = nonceDe(pedir("/login").headers.get("content-security-policy"));
    expect(um).not.toBe(outro);
  });

  it("entrega o mesmo nonce à renderização, pelos headers da requisição", () => {
    const resposta = pedir("/login");
    const nonce = nonceDe(resposta.headers.get("content-security-policy"));
    // O Next repassa à renderização os headers marcados como `x-middleware-request-*`.
    expect(resposta.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
    expect(nonceDe(resposta.headers.get("x-middleware-request-content-security-policy"))).toBe(nonce);
  });

  it("não aceita nonce escolhido pelo cliente", () => {
    const resposta = proxy(
      new NextRequest("https://web.test/login", { headers: { "x-nonce": "do-cliente" } }),
    );
    expect(resposta.headers.get("x-middleware-request-x-nonce")).not.toBe("do-cliente");
  });
});
