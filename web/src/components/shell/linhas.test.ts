import { afterEach, describe, expect, it } from "vitest";
import { focarNaLista, mostrarOFoco } from "./linhas";

const ID = "a".repeat(32);

/** As duas listas da página, a da barra e a da gaveta, com a mesma conversa. Só uma está à vista. */
function duasListas({ escondida }: { escondida: 0 | 1 }): { aVista: HTMLElement } {
  const linha = `<div data-conversa="${ID}"><a href="/x">Conversa</a></div>`;
  const lista = `<nav data-lista tabindex="-1"><div data-rola>${linha}</div></nav>`;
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

describe("mostrarOFoco", () => {
  /** A lista mostra 46 px, e o link fica a 328 px do começo dela: a linha a 320, e ele a 8 da linha. */
  function listaComLink({ altura = 40, rolada = 0 } = {}) {
    const { aVista } = duasListas({ escondida: 0 });
    const lista = aVista.querySelector<HTMLElement>("[data-rola]")!;
    const linha = lista.querySelector<HTMLElement>("[data-conversa]")!;
    const link = lista.querySelector("a")!;
    // O jsdom não desenha a página, e nele toda medida é zero.
    Object.defineProperties(lista, { offsetTop: { value: 145 }, clientHeight: { value: 46 } });
    Object.defineProperties(linha, { offsetTop: { value: 320 }, offsetParent: { value: lista } });
    Object.defineProperties(link, {
      offsetTop: { value: 8 },
      offsetHeight: { value: altura },
      offsetParent: { value: linha },
    });
    lista.scrollTop = rolada;
    return { lista, linha, link };
  }

  it.each([
    ["acima da parte à vista", 500, 328],
    ["abaixo dela", 100, 322],
    ["cortado em cima", 330, 328],
    ["cortado embaixo", 317, 322],
    ["inteiro à vista", 325, 325],
  ])("o link vai ficar %s: a lista rola o mínimo para ele aparecer inteiro", (_, rolada, depois) => {
    const { lista, linha, link } = listaComLink({ rolada });
    link.focus();
    mostrarOFoco(linha);
    expect(lista.scrollTop).toBe(depois);
  });

  it("mais alto que a lista, ele aparece pelo começo", () => {
    const { lista, linha, link } = listaComLink({ altura: 60 });
    link.focus();
    mostrarOFoco(linha);
    expect(lista.scrollTop).toBe(328);
  });

  it("não rola quando quem tem o foco não está no que cresceu", () => {
    const { lista, linha, link } = listaComLink();
    lista.parentElement!.focus();
    mostrarOFoco(linha);
    link.focus();
    mostrarOFoco(null);
    expect(lista.scrollTop).toBe(0);
  });
});
