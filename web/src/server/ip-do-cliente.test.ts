// @vitest-environment node
import { describe, expect, it } from "vitest";
import { ipDoCliente, levarIpDoCliente } from "./ip-do-cliente";

describe("ipDoCliente", () => {
  it.each([
    ["203.0.113.7", "203.0.113.7"],
    ["  203.0.113.7 ", "203.0.113.7"],
    ["2001:db8::1", "2001:db8::1"],
  ])("aceita %j", (valor, esperado) => {
    expect(ipDoCliente(valor)).toBe(esperado);
  });

  it.each([
    [null],
    [""],
    ["localhost"],
    ["999.1.1.1"],
    ["203.0.113.7:8080"],
    ["1.2.3.4, 203.0.113.7"],
    ["203.0.113.7 extra"],
    ["<script>"],
  ])("recusa %j", (valor) => {
    expect(ipDoCliente(valor)).toBeNull();
  });
});

describe("levarIpDoCliente", () => {
  it("escreve o mesmo IP nos dois headers, por cima do que houver", () => {
    const destino = new Headers({ "x-real-ip": "1.1.1.1", "x-forwarded-for": "2.2.2.2" });
    levarIpDoCliente(new Headers({ "x-real-ip": "203.0.113.7", "x-forwarded-for": "9.9.9.9" }), destino);
    expect(destino.get("x-real-ip")).toBe("203.0.113.7");
    expect(destino.get("x-forwarded-for")).toBe("203.0.113.7");
  });

  it("sem IP válido na origem, tira os dois headers do destino", () => {
    const destino = new Headers({ "x-real-ip": "1.1.1.1", "x-forwarded-for": "2.2.2.2" });
    levarIpDoCliente(new Headers({ "x-forwarded-for": "9.9.9.9" }), destino);
    expect(destino.has("x-real-ip")).toBe(false);
    expect(destino.has("x-forwarded-for")).toBe(false);
  });
});
