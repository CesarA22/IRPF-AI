// @vitest-environment node
import { describe, expect, it } from "vitest";
import { cookieDeSessao, ehCookieDeSessao, rotaPublica, saltosConfiaveis } from "./sessao";

describe("cookieDeSessao", () => {
  it.each([
    ["irpf_sessao=abc", "irpf_sessao=abc"],
    ["tema=escuro; irpf_sessao=a%3Db==; outro=1", "irpf_sessao=a%3Db=="],
    ["irpf_sessao_antiga=zzz; irpf_sessao=abc", "irpf_sessao=abc"],
    ["irpf_sessao=", null],
    ["outro=1", null],
    ["", null],
    [null, null],
  ])("%j -> %j", (header, esperado) => {
    expect(cookieDeSessao(header)).toBe(esperado);
  });
});

describe("ehCookieDeSessao", () => {
  it.each([
    ["irpf_sessao=abc; HttpOnly; Secure; SameSite=Lax; Path=/", true],
    ['irpf_sessao=""; Max-Age=0; Path=/', true],
    [" irpf_sessao =abc", true],
    ["irpf_sessao_antiga=abc; Path=/", false],
    ["outro=1; Path=/", false],
    ["outro=irpf_sessao=abc", false],
    ["", false],
  ])("%j -> %j", (setCookie, esperado) => {
    expect(ehCookieDeSessao(setCookie)).toBe(esperado);
  });
});

describe("rotaPublica", () => {
  it.each(["/login", "/c/abc123", "/icon.svg"])("%s abre sem sessão", (caminho) => {
    expect(rotaPublica(caminho)).toBe(true);
  });

  it.each([
    "/",
    "/conversas/a1f0c3d2e4b5a6978877f6e5d4c3b2a1",
    // Começar com "login" ou terminar em ".algo" não torna a rota pública.
    "/loginx",
    "/login/extra",
    "/conversas/abc.def",
    "/qualquer.png",
    "/c",
    "/c/abc/def",
  ])("%s exige sessão", (caminho) => {
    expect(rotaPublica(caminho)).toBe(false);
  });
});

describe("saltosConfiaveis", () => {
  it.each([
    [undefined, 1],
    ["", 1],
    ["1", 1],
    ["2", 2],
    // Valor inválido não derruba o app nem amplia a confiança: vale o padrão.
    ["0", 1],
    ["-1", 1],
    ["1.5", 1],
    ["dois", 1],
  ])("%j -> %i", (valor, esperado) => {
    expect(saltosConfiaveis(valor)).toBe(esperado);
  });
});
