import { describe, expect, it } from "vitest";
import { tipoDaColuna } from "./tabela-de-dados";

describe("tipoDaColuna", () => {
  it.each([
    [["14", "7", "0"], "numero"],
    [["1.234", "12,5", "1.234.567,89"], "numero"],
    [["35 %", "7%"], "numero"],
    [["14", "—"], "numero"],
    [["TI-IMOVEL", "TI-CONTA-APLICACAO"], "codigo"],
    [["CT-001", "V-012"], "codigo"],
    [["aprovado", "proposto"], "status"],
    [["ativo", "passivo"], "texto"],
    [["CT-001 e CT-003", "—"], "texto"],
    [["2026-12-22"], "texto"],
    [["14", "catorze"], "texto"],
    [["—", ""], "texto"],
    [[], "texto"],
  ])("%j -> %s", (celulas, tipo) => {
    expect(tipoDaColuna(celulas)).toBe(tipo);
  });
});
