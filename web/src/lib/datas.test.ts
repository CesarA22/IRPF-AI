import { describe, expect, it } from "vitest";
import { agruparPorData, grupoDaData } from "./datas";

/** Horário local, para o teste valer em qualquer fuso. */
const local = (ano: number, mes: number, dia: number, hora = 12, minuto = 0) =>
  new Date(ano, mes - 1, dia, hora, minuto);
const AGORA = local(2026, 12, 22, 14, 30);

describe("grupoDaData", () => {
  it.each([
    ["hoje cedo", local(2026, 12, 22, 0, 5), "hoje"],
    ["ontem tarde da noite (menos de 24 h atrás)", local(2026, 12, 21, 23, 55), "ontem"],
    ["ontem cedo", local(2026, 12, 21, 0, 1), "ontem"],
    ["2 dias atrás", local(2026, 12, 20), "7dias"],
    ["7 dias atrás", local(2026, 12, 15), "7dias"],
    ["8 dias atrás", local(2026, 12, 14), "30dias"],
    ["30 dias atrás", local(2026, 11, 22), "30dias"],
    ["31 dias atrás", local(2026, 11, 21), "anteriores"],
    ["ano passado", local(2025, 12, 22), "anteriores"],
  ])("%s -> %s", (_, data, grupo) => {
    expect(grupoDaData(data.toISOString(), AGORA)).toBe(grupo);
  });

  it("trata data no futuro (relógios diferentes) como hoje", () => {
    expect(grupoDaData(local(2026, 12, 23, 1).toISOString(), AGORA)).toBe("hoje");
  });
});

describe("agruparPorData", () => {
  it("mantém a ordem recebida e omite grupos vazios", () => {
    const itens = [
      { id: "a", atualizada_em: local(2026, 12, 22, 9).toISOString() },
      { id: "b", atualizada_em: local(2026, 12, 22, 8).toISOString() },
      { id: "c", atualizada_em: local(2026, 12, 10).toISOString() },
      { id: "d", atualizada_em: local(2026, 1, 3).toISOString() },
    ];
    expect(
      agruparPorData(itens, AGORA).map(({ grupo, itens: doGrupo }) => [grupo, doGrupo.map((i) => i.id)]),
    ).toEqual([
      ["hoje", ["a", "b"]],
      ["30dias", ["c"]],
      ["anteriores", ["d"]],
    ]);
  });

  it("devolve lista vazia quando não há itens", () => {
    expect(agruparPorData([], AGORA)).toEqual([]);
  });
});
