import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { focarNaLista, mostrarOFoco } from "./linhas";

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

  it("sem lista à vista, leva ao botão que a abre nesta largura", () => {
    duasListas({ escondida: 0 }).aVista.parentElement!.setAttribute("inert", "");
    // No navegador, o da outra largura não é desenhado. O jsdom só recusa o foco do que está desligado.
    document.body.insertAdjacentHTML(
      "beforeend",
      "<button data-abre-a-lista disabled>Da outra</button><button data-abre-a-lista>Desta</button>",
    );
    const desta = document.querySelector<HTMLElement>("[data-abre-a-lista]:enabled")!;
    for (const conversa of [ID, null]) {
      desta.blur();
      focarNaLista(conversa);
      expect(desta).toHaveFocus();
    }
  });
});

it("mostrarOFoco só rola a lista quando quem tem o foco está no que cresceu", () => {
  const rolar = vi.spyOn(Element.prototype, "scrollIntoView");
  onTestFinished(() => rolar.mockRestore());
  const { aVista } = duasListas({ escondida: 0 });
  const [linha, link] = [aVista.querySelector<HTMLElement>("[data-conversa]")!, aVista.querySelector("a")!];
  aVista.focus();
  mostrarOFoco(linha);
  mostrarOFoco(null);
  expect(rolar).not.toHaveBeenCalled();
  link.focus();
  mostrarOFoco(linha);
  expect(rolar).toHaveBeenCalledExactlyOnceWith({ block: "nearest" });
  expect(rolar.mock.contexts).toEqual([link]);
});
