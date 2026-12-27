import { describe, expect, it } from "vitest";
import { comoChamar, horaDeBrasilia, inicialDe, saudacaoDas } from "./saudacao";

describe("saudacaoDas", () => {
  it("muda às 5 h, ao meio-dia e às 18 h", () => {
    const dia = Array.from({ length: 24 }, (_, hora) => saudacaoDas(hora));
    expect(dia).toEqual([
      ...Array<string>(5).fill("Boa noite"),
      ...Array<string>(7).fill("Bom dia"),
      ...Array<string>(6).fill("Boa tarde"),
      ...Array<string>(6).fill("Boa noite"),
    ]);
  });
});

describe("horaDeBrasilia", () => {
  it.each([
    ["2026-12-26T02:59:00Z", 23],
    ["2026-12-26T03:00:00Z", 0],
    ["2026-12-26T20:59:00Z", 17],
    ["2026-12-26T21:00:00Z", 18],
  ])("em %s são %i h", (instante, hora) => {
    expect(horaDeBrasilia(new Date(instante))).toBe(hora);
  });
});

describe("comoChamar", () => {
  it.each([
    ["Helena Prado", "Helena"],
    ["  Helena   Prado ", "Helena"],
    ["Helena", "Helena"],
    ["Dra. Helena Prado", "Dra. Helena"],
    ["Profa. Dra. Helena Prado", "Profa. Dra. Helena"],
    ["João-Pedro Dias", "João-Pedro"],
    ["Dr.", "Dr."],
    ["", ""],
    ["   ", ""],
  ])("%j é chamado de %j", (nome, chamado) => {
    expect(comoChamar(nome)).toBe(chamado);
  });
});

describe("inicialDe", () => {
  it.each([
    ["Helena Prado", "H"],
    ["Dra. Helena Prado", "H"],
    ["Profa. Dra. Ângela Prado", "Â"],
    ["Dr.", "D"],
    ["𝒜na Prado", "𝒜"],
    ["", ""],
  ])("a de %j é %j", (nome, inicial) => {
    expect(inicialDe(nome)).toBe(inicial);
  });
});
