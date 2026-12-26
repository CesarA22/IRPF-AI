import { describe, expect, it } from "vitest";
import { novoConversaId, novoTurnoId } from "./turno-id";

describe("novoTurnoId", () => {
  it("gera um hex de 32, diferente a cada chamada", () => {
    const ids = new Set(Array.from({ length: 200 }, () => novoTurnoId()));
    expect(ids.size).toBe(200);
    for (const id of ids) {
      expect(id).toMatch(/^[0-9a-f]{32}$/);
      expect(id).not.toMatch(/[0-9]{11}/);
    }
  });

  it("gera outro quando o sorteado tem onze dígitos seguidos (a API o recusaria)", () => {
    const sorteados = [
      "a1b2c3d4-0123-4567-8901-2abcdefabcde", // "01234567890" + "12": onze dígitos seguidos
      "12345678-9012-4abc-8def-abcdefabcdef", // começa com doze dígitos
      "a1b2c3d4-e5f6-4a7b-8c9d-e0f1a2b3c4d5",
    ];
    let chamadas = 0;
    const id = novoTurnoId(() => sorteados[chamadas++] ?? "");
    expect(id).toBe("a1b2c3d4e5f64a7b8c9de0f1a2b3c4d5");
    expect(chamadas).toBe(3);
  });
});

describe("novoConversaId", () => {
  it("segue o formato e a regra do turno: hex de 32, sem onze dígitos seguidos", () => {
    const ids = new Set(Array.from({ length: 200 }, () => novoConversaId()));
    expect(ids.size).toBe(200);
    for (const id of ids) {
      expect(id).toMatch(/^[0-9a-f]{32}$/);
      expect(id).not.toMatch(/[0-9]{11}/);
    }
    const sorteados = ["12345678-9012-4abc-8def-abcdefabcdef", "a1b2c3d4-e5f6-4a7b-8c9d-e0f1a2b3c4d5"];
    let chamadas = 0;
    expect(novoConversaId(() => sorteados[chamadas++] ?? "")).toBe("a1b2c3d4e5f64a7b8c9de0f1a2b3c4d5");
  });
});
