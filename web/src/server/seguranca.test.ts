// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  CABECALHOS_DO_LINK_PUBLICO,
  CABECALHOS_FIXOS,
  gerarNonce,
  POLITICA_DA_API,
  politicaDeConteudo,
} from "./seguranca";

const diretivas = (politica: string) =>
  Object.fromEntries(
    politica
      .split(";")
      .map((d) => d.trim())
      .filter(Boolean)
      .map((d) => [d.split(" ")[0]!, d.split(" ").slice(1)]),
  );

describe("politicaDeConteudo", () => {
  const producao = diretivas(politicaDeConteudo("abc123", { desenvolvimento: false }));

  it("só roda script com o nonce da requisição: nada de inline nem de eval", () => {
    expect(producao["script-src"]).toEqual(["'self'", "'nonce-abc123'", "'strict-dynamic'"]);
  });

  it("folha de estilo também só com o nonce", () => {
    expect(producao["style-src"]).toEqual(["'self'", "'nonce-abc123'"]);
    expect(producao["style-src"]).not.toContain("'unsafe-inline'");
  });

  it("fecha o que o app não usa e proíbe embutir a página em frame", () => {
    expect(producao["default-src"]).toEqual(["'self'"]);
    expect(producao["object-src"]).toEqual(["'none'"]);
    expect(producao["base-uri"]).toEqual(["'none'"]);
    expect(producao["frame-src"]).toEqual(["'none'"]);
    expect(producao["frame-ancestors"]).toEqual(["'none'"]);
    expect(producao["form-action"]).toEqual(["'self'"]);
    // Imagem, fonte e chamada de rede: só o próprio domínio (nem `data:`, nem `blob:`).
    expect(producao["img-src"]).toEqual(["'self'"]);
    expect(producao["font-src"]).toEqual(["'self'"]);
    expect(producao["connect-src"]).toEqual(["'self'"]);
  });

  it("cabe em uma linha de cabeçalho", () => {
    expect(politicaDeConteudo("abc123", { desenvolvimento: false })).not.toMatch(/[\r\n]/);
  });

  it("no servidor de desenvolvimento libera só o que o próprio Next exige", () => {
    const dev = diretivas(politicaDeConteudo("abc123", { desenvolvimento: true }));
    expect(dev["script-src"]).toContain("'unsafe-eval'");
    expect(dev["script-src"]).toContain("'nonce-abc123'");
    expect(dev["frame-ancestors"]).toEqual(["'none'"]);
  });
});

describe("gerarNonce", () => {
  it("gera um valor novo a cada chamada, com 128 bits ou mais, só em caracteres de base64", () => {
    const nonces = new Set(Array.from({ length: 50 }, gerarNonce));
    expect(nonces.size).toBe(50);
    for (const nonce of nonces) {
      expect(nonce).toMatch(/^[A-Za-z0-9+/]+={0,2}$/);
      expect(Buffer.from(nonce, "base64").length).toBeGreaterThanOrEqual(16);
    }
  });
});

describe("cabeçalhos fixos", () => {
  const fixos = Object.fromEntries(CABECALHOS_FIXOS.map(({ key, value }) => [key.toLowerCase(), value]));

  it("tem os cabeçalhos pedidos, com os valores combinados", () => {
    expect(fixos["x-frame-options"]).toBe("DENY");
    expect(fixos["x-content-type-options"]).toBe("nosniff");
    expect(fixos["referrer-policy"]).toBe("strict-origin-when-cross-origin");
  });

  it("nenhuma resposta é para buscador: nem página, nem repasse da API, nem arquivo", () => {
    expect(fixos["x-robots-tag"]).toBe("noindex, nofollow");
  });

  it("HSTS vale por dois anos e não alcança subdomínios, que podem não ser nossos", () => {
    expect(fixos["strict-transport-security"]).toBe("max-age=63072000");
  });

  it("a política de permissões desliga os recursos do aparelho, que o app não usa", () => {
    const permissoes = fixos["permissions-policy"]!;
    for (const recurso of ["camera", "microphone", "geolocation", "payment", "usb"]) {
      expect(permissoes).toContain(`${recurso}=()`);
    }
  });

  it("resposta da API pelo repasse não carrega nada nem entra em frame", () => {
    expect(POLITICA_DA_API).toBe("default-src 'none'; frame-ancestors 'none'");
  });
});

describe("cabeçalhos do link público", () => {
  const doLink = Object.fromEntries(
    CABECALHOS_DO_LINK_PUBLICO.map(({ key, value }) => [key.toLowerCase(), value]),
  );

  it("o endereço tem o token: a página não passa a origem a nenhum outro lugar", () => {
    expect(doLink["referrer-policy"]).toBe("no-referrer");
  });

  it("nada guarda a página: o link revogado para de abrir na hora", () => {
    expect(doLink["cache-control"]).toBe("no-store");
  });
});
