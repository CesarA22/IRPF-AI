import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CitacaoPublica } from "@/lib/api/tipos";
import { agruparFontes } from "./fontes";
import { FontesPublicas } from "./fontes-publicas";

const fonte = (ref: string, extra: Partial<CitacaoPublica> = {}): CitacaoPublica => ({
  ref,
  label: ref.slice(0, ref.indexOf(":")),
  texto: null,
  status: null,
  ...extra,
});

const CITACOES: CitacaoPublica[] = [
  fonte("Consulta:1"),
  fonte("TipoItem:TI-IMOVEL", { status: "aprovado" }),
  fonte("Dossie:SINT-CT-001"),
  fonte("TipoItem:TI-CRIPTOATIVO", { status: "proposto" }),
  fonte("Dossie:SINT-CT-003"),
  fonte("Dossie:SINT-CT-001"),
  fonte("PessoaFisica:pessoa-1"),
  fonte("Trecho:IN-2255/art-3", { texto: "A pessoa física residente declara os bens no exterior." }),
];

describe("agruparFontes", () => {
  it("agrupa por tipo de nó, na ordem em que cada tipo aparece, sem repetir a mesma fonte", () => {
    const grupos = agruparFontes(CITACOES);
    expect(grupos.map((g) => [g.label, g.rotulo, g.fontes.map((f) => f.chave)])).toEqual([
      ["Consulta", "Consulta ao grafo", ["1"]],
      ["TipoItem", "Tipo de item", ["TI-IMOVEL", "TI-CRIPTOATIVO"]],
      ["Dossie", "Dossiê", ["SINT-CT-001", "SINT-CT-003"]],
      ["PessoaFisica", "Contribuinte", ["pessoa-1"]],
      ["Trecho", "Trecho", ["IN-2255/art-3"]],
    ]);
    expect(grupos[1]?.fontes[1]).toMatchObject({ proposto: true });
    expect(grupos[4]?.fontes[0]?.texto).toBe("A pessoa física residente declara os bens no exterior.");
  });

  it("sem citações, nenhum grupo", () => {
    expect(agruparFontes([])).toEqual([]);
  });
});

describe("FontesPublicas", () => {
  it("resposta sem citação não mostra o bloco", () => {
    const { container } = render(<FontesPublicas citacoes={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("mostra o total de fontes distintas, recolhido, e abre sem JavaScript (details)", () => {
    const { container } = render(<FontesPublicas citacoes={CITACOES} />);
    const bloco = container.querySelector("details");
    expect(bloco).not.toBeNull();
    expect(bloco).not.toHaveAttribute("open");
    expect(container.querySelector("summary")).toHaveTextContent("7 fontes");
  });

  it("uma fonte só fica no singular", () => {
    const { container } = render(<FontesPublicas citacoes={[fonte("Dossie:SINT-CT-001")]} />);
    expect(container.querySelector("summary")).toHaveTextContent(/^1 fonte$/);
  });

  it("lista as fontes por tipo, com a chave em mono, o selo de proposto e o trecho citado", () => {
    render(<FontesPublicas citacoes={CITACOES} />);
    const tipos = screen.getByRole("group", { name: "Tipo de item" });
    expect(
      within(tipos)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["TI-IMOVEL", "TI-CRIPTOATIVOproposto"]);
    expect(within(tipos).getByText("TI-IMOVEL")).toHaveClass("font-mono");
    expect(within(tipos).getByText("proposto")).toHaveClass("bg-warning-bg");
    const trechos = screen.getByRole("group", { name: "Trecho" });
    expect(
      within(trechos).getByText("A pessoa física residente declara os bens no exterior."),
    ).toBeInTheDocument();
  });

  it("o trecho citado mantém as linhas e o recuo da fonte", () => {
    const texto = "São dedutíveis:\n- as médicas, exceto:\n  - as reembolsadas.";
    render(<FontesPublicas citacoes={[fonte("Dispositivo:q1", { texto })]} />);
    const trecho = screen.getByText(/São dedutíveis/);
    expect(trecho.textContent).toBe(texto);
    expect(trecho).toHaveClass("whitespace-pre-wrap");
  });

  it("a consulta ao grafo aparece como contagem: nada da consulta em si", () => {
    render(<FontesPublicas citacoes={[fonte("Consulta:1"), fonte("Consulta:2")]} />);
    expect(screen.getByRole("group", { name: "Consulta ao grafo" })).toHaveTextContent(/2 consultas$/);
  });
});
