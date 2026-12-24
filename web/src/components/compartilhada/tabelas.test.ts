import { describe, expect, it } from "vitest";
import { rehypeTabelas, type No } from "./tabelas";

const texto = (value: string): No => ({ type: "text", value });
const el = (tagName: string, children: No[] = [], properties: Record<string, unknown> = {}): No => ({
  type: "element",
  tagName,
  properties,
  children,
});
const linha = (tag: "td" | "th", celulas: string[]) =>
  el(
    "tr",
    celulas.map((c) => el(tag, [texto(c)])),
  );
const tabela = (colunas: string[], linhas: string[][]) =>
  el("table", [
    el("thead", [linha("th", colunas)]),
    texto("\n"),
    el(
      "tbody",
      linhas.map((l) => linha("td", l)),
    ),
  ]);

const tipos = (no: No): unknown[][] =>
  (no.children ?? [])
    .filter((grupo) => grupo.type === "element")
    .flatMap((grupo) => grupo.children ?? [])
    .map((tr) => (tr.children ?? []).map((celula) => celula.properties?.["data-tipo"]));

describe("rehypeTabelas", () => {
  it("anota em cada célula o tipo da coluna, decidido pelo corpo da tabela", () => {
    const t = tabela(
      ["Tipo", "Código", "Status", "Itens", "Quais"],
      [
        ["Imóvel", "TI-IMOVEL", "aprovado", "6", "SINT-CT-001, SINT-CT-003, SINT-CT-004 e SINT-CT-006"],
        ["Criptoativo", "TI-CRIPTOATIVO", "proposto", "1.204", "—"],
      ],
    );
    rehypeTabelas()({ type: "root", children: [t] });
    expect(tipos(t)).toEqual([
      ["texto", "codigo", "status", "numero", "texto-longo"],
      ["texto", "codigo", "status", "numero", "texto-longo"],
      ["texto", "codigo", "status", "numero", "texto-longo"],
    ]);
  });

  it("o parágrafo só em negrito logo antes da tabela vira o título dela", () => {
    const t = tabela(["A"], [["1"]]);
    const raiz: No = {
      type: "root",
      children: [el("p", [el("strong", [texto("Tipos de ativo")])]), texto("\n"), t],
    };
    rehypeTabelas()(raiz);
    expect(t.properties?.["data-titulo"]).toBe("Tipos de ativo");
  });

  it("parágrafo comum antes da tabela não é título", () => {
    const t = tabela(["A"], [["1"]]);
    rehypeTabelas()({
      type: "root",
      children: [el("p", [texto("Veja: "), el("strong", [texto("a tabela")])]), t],
    });
    expect(t.properties?.["data-titulo"]).toBeUndefined();
  });

  it("linha com células a menos não quebra: a coluna que falta não conta", () => {
    const t = tabela(["A", "B"], [["1", "2"], ["3"]]);
    rehypeTabelas()({ type: "root", children: [t] });
    expect(tipos(t)).toEqual([["numero", "numero"], ["numero", "numero"], ["numero"]]);
  });

  it("acha a tabela dentro de outros blocos", () => {
    const t = tabela(["A"], [["x"]]);
    rehypeTabelas()({
      type: "root",
      children: [el("blockquote", [el("p", [el("strong", [texto("Título")])]), t])],
    });
    expect(t.properties?.["data-titulo"]).toBe("Título");
  });
});
