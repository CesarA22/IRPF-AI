import { afterEach, describe, expect, it, vi } from "vitest";
import { depoisDeSair } from "./saida-da-lista";

const CONVERSA = { id: "a".repeat(32), titulo: "Tipos de ativo" };
const DITA = "Conversa arquivada. Dá para desfazer no fim da lista. Tipos de ativo";
const AVISO = `data-aviso="${CONVERSA.id}"`;
const noAviso = () => document.querySelector("[data-aviso]");
const naLista = () => document.querySelector("[data-lista]");

afterEach(() => document.body.replaceChildren());

describe("depois de sair pelo teclado, a saída é dita uma vez: por quem recebe o foco, ou pela região", () => {
  it.each([
    ["o aviso recebe o foco", `<div ${AVISO} tabindex="-1"></div>`, noAviso, []],
    ["o aviso não pode recebê-lo", `<div ${AVISO}></div>`, naLista, [[DITA]]],
    ["não há aviso na página", "", naLista, [[DITA]]],
    ["o aviso está na gaveta que fecha", `<div inert><p ${AVISO}></p></div>`, () => document.body, [[DITA]]],
  ])("%s", (_, aviso, comOFoco, ditas) => {
    document.body.innerHTML = `<nav data-lista tabindex="-1"></nav>${aviso}`;
    const anunciar = vi.fn();
    depoisDeSair("arquivar", CONVERSA, true, anunciar);
    expect(comOFoco()).toHaveFocus();
    expect(anunciar.mock.calls).toEqual(ditas);
  });
});
