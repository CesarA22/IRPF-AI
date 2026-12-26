import { afterEach, describe, expect, it } from "vitest";
import { focarNaLista } from "./linhas";

const ID = "a".repeat(32);

/** As duas listas da página, a da barra e a da gaveta, com a mesma conversa. Só uma está à vista. */
function duasListas({ escondida }: { escondida: 0 | 1 }): { aVista: HTMLElement } {
  const lista = `<nav data-lista tabindex="-1"><div data-conversa="${ID}"><a href="/x">Conversa</a></div></nav>`;
  document.body.innerHTML = [0, 1]
    .map((n) => `<div${n === escondida ? " inert" : ""}>${lista}</div>`)
    .join("");
  return { aVista: document.querySelectorAll<HTMLElement>("[data-lista]")[1 - escondida]! };
}
afterEach(() => document.body.replaceChildren());

describe("focarNaLista", () => {
  it.each([
    ["a barra recolhida", 0],
    ["a gaveta que está saindo", 1],
  ] as const)("não leva o foco para %s", (_, escondida) => {
    const { aVista } = duasListas({ escondida });
    focarNaLista(ID);
    expect(aVista.querySelector("a")).toHaveFocus();
    focarNaLista(null);
    expect(aVista).toHaveFocus();
    focarNaLista("outra");
    expect(aVista).toHaveFocus();
  });
});
