// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";
import { GET } from "./route";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GET /healthz", () => {
  it("responde 200 com no-store e um corpo fixo, sem nada do ambiente", async () => {
    const resposta = await GET();
    expect(resposta.status).toBe(200);
    expect(resposta.headers.get("cache-control")).toBe("no-store");
    expect(resposta.headers.get("content-type")).toContain("application/json");
    expect(await resposta.json()).toEqual({ status: "ok" });
  });

  it("não chama a API: se chamasse, uma queda da API faria a hospedagem reiniciar o web", async () => {
    const buscar = vi.spyOn(globalThis, "fetch");
    await GET();
    expect(buscar).not.toHaveBeenCalled();
  });
});
