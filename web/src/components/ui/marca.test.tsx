import { readFileSync } from "node:fs";
import path from "node:path";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Marca, Simbolo } from "./marca";

const ler = (arquivo: string) => readFileSync(path.join(import.meta.dirname, "../..", arquivo), "utf8");

/** As formas do desenho, na ordem, sem as cores. */
const formas = (svg: ParentNode) =>
  [...svg.querySelectorAll("path, g rect, svg > rect:last-child")].map((forma) =>
    ["d", "y", "width", "height", "rx"].map((nome) => forma.getAttribute(nome)),
  );

describe("Marca", () => {
  it("põe o símbolo ao lado do nome, e o leitor de tela ouve só o nome", () => {
    const { container } = render(<Marca />);
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(container).toHaveTextContent(/^IRPF AI$/);
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("o navegador não recorta a ponta do desenho, que não cai em pixels inteiros", () => {
    const { container } = render(<Simbolo className="h-3" />);
    expect(container.querySelector("svg")).toHaveClass("overflow-visible");
  });

  it("o favicon tem o mesmo desenho, nos tokens da marca", () => {
    const icone = new DOMParser().parseFromString(ler("app/icon.svg"), "image/svg+xml");
    const { container } = render(<Simbolo className="h-3" />);
    expect(formas(container)).toHaveLength(7);
    expect(formas(icone)).toEqual(formas(container));

    const tema = ler("styles/theme.css");
    const token = (nome: string) => new RegExp(`--color-${nome}: (oklch\\([^)]+\\));`).exec(tema)?.[1];
    const cores = ["svg > rect", "g"].map((parte) => icone.querySelector(parte)!.getAttribute("fill"));
    expect(cores).toEqual([token("brand"), token("on-brand")]);
    expect(cores.every(Boolean)).toBe(true);
  });
});
