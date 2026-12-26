import { afterEach, describe, expect, it } from "vitest";
import { focoEmUso } from "./foco";

afterEach(() => document.body.replaceChildren());

describe("focoEmUso", () => {
  it.each([
    ["ninguém tem o foco", "<p>Texto</p>", false],
    ["um campo da barra lateral", "<aside><input autofocus></aside>", true],
    [
      "um item do menu aberto",
      '<div role="menu" data-state="open"><a href="/" autofocus>Renomear</a></div>',
      true,
    ],
    [
      "um botão do diálogo aberto",
      '<div role="dialog" data-state="open"><button autofocus></button></div>',
      true,
    ],
    ["o aviso da conversa que saiu", '<div data-aviso tabindex="-1" autofocus></div>', true],
    ["o Desfazer do aviso", "<div data-aviso><button autofocus>Desfazer</button></div>", true],
    [
      "um link da gaveta que já fecha",
      '<div role="dialog" data-state="closed"><a href="/" autofocus>Nova conversa</a></div>',
      false,
    ],
    ["o link em que a pessoa clicou", '<aside><a href="/" autofocus>Nova conversa</a></aside>', false],
    ["o botão que abriu o menu", '<button data-state="open" autofocus></button>', false],
    ["o campo da tela que está saindo", '<div id="conteudo"><textarea autofocus></textarea></div>', false],
  ])("%s", (_, html, emUso) => {
    document.body.innerHTML = html;
    document.querySelector<HTMLElement>("[autofocus]")?.focus();
    expect(focoEmUso()).toBe(emUso);
  });
});
