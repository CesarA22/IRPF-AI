import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversasDeExemplo } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { TelaConversa } from "@/components/conversa/tela-conversa";
import { TelaNovaConversa } from "@/components/conversa/tela-nova-conversa";
import { definirCsrf } from "@/lib/api/cliente";
import {
  aviso,
  controlarLargura,
  erro,
  linkDe,
  lista,
  nomes,
  opcoesDe,
  semAviso,
  tela,
  usuario,
} from "@/test/barra";
import { segurarOChat } from "@/test/chat";
import { renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useParams: () => ({}), useRouter: () => router }));

const NOME = "Tipos de ativo por contribuinte";
const ANTIGA = "Carnê-leão de aluguéis";
const ARQUIVADAS = [ANTIGA, "Conferência do informe de rendimentos"];

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(AGORA);
  definirCsrf(CSRF_MOCK);
});

const botao = () => screen.getByRole("button", { name: "Arquivadas" });
const voltar = () => usuario.click(screen.getByRole("button", { name: "Voltar para as conversas" }));
const abrirMenu = () => usuario.click(screen.getByRole("button", { name: "Abrir menu" }));

/** Da lista principal, já carregada, para a das arquivadas. */
async function abrirArquivadas() {
  await linkDe(NOME);
  await usuario.click(botao());
}
async function escolher(nome: string, acao: string) {
  await linkDe(nome);
  await usuario.click(opcoesDe(nome));
  await usuario.click(await screen.findByRole("menuitem", { name: acao }));
}

describe("a lista das arquivadas", () => {
  it("a primeira lista já vem no lugar, sem o `style` que a CSP barraria no HTML do servidor", async () => {
    renderizar(tela());
    await linkDe(NOME);
    expect(lista().firstElementChild).not.toHaveAttribute("style");
  });

  it("abre com o foco na lista, e voltar devolve o foco ao botão", async () => {
    renderizar(tela());
    await linkDe(NOME);
    const cabecalho = () => screen.queryByRole("heading", { level: 2, name: "Arquivadas" });
    expect(cabecalho()).not.toBeInTheDocument();
    // O leitor de tela diz o nome que a lista tem quando o foco chega.
    const ditas: unknown[] = [];
    lista().addEventListener("focus", () => ditas.push(lista().ariaLabel));
    await usuario.click(botao());
    expect(lista()).toHaveFocus();
    expect(ditas).toEqual(["Conversas arquivadas"]);
    expect(cabecalho()).toBeInTheDocument();
    expect(botao()).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(nomes()).toEqual(ARQUIVADAS));

    await voltar();
    expect(botao()).toHaveFocus();
    expect(botao()).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("navigation", { name: "Conversas" })).toBeInTheDocument();
    expect(nomes()).toContain(NOME);
    expect(nomes()).not.toContain(ANTIGA);
  });

  it("o mesmo botão volta, e o segundo clique de um duplo não desfaz o primeiro", async () => {
    renderizar(tela());
    await linkDe(NOME);
    await usuario.dblClick(botao());
    expect(lista()).toHaveAccessibleName("Conversas arquivadas");
    await usuario.click(botao());
    expect(lista()).toHaveAccessibleName("Conversas");
    expect(botao()).toHaveFocus();
    await usuario.keyboard("{Enter}");
    expect(lista()).toHaveAccessibleName("Conversas arquivadas");
  });

  it("a lista que entra começa do alto", async () => {
    renderizar(tela());
    await linkDe(NOME);
    lista().firstElementChild!.scrollTop = 200;
    await usuario.click(botao());
    expect(lista().firstElementChild!.scrollTop).toBe(0);
  });

  it("a barra e o menu mostram a mesma lista", async () => {
    const largura = controlarLargura();
    renderizar(tela());
    await abrirArquivadas();
    largura(false);
    await abrirMenu();
    await waitFor(() => expect(nomes()).toEqual(ARQUIVADAS));
    await voltar();
    largura(true);
    expect(nomes()).toContain(NOME);
  });

  it("a trava de rolagem do menu deixa a roda e o dedo passarem quando a barra não cabe na janela", async () => {
    const largura = controlarLargura();
    renderizar(tela());
    largura(false);
    await abrirMenu();
    const menu = screen.getByRole("dialog", { name: "Menu" });
    const rodape = within(menu).getByRole("button", { name: "Arquivadas" });
    // A trava não vale no que está selecionado, e o clique no jsdom deixa uma seleção.
    getSelection()!.removeAllRanges();
    // O que ela barra volta cancelado, e nada rola.
    const passaram = () => [
      fireEvent.wheel(rodape, { deltaY: -100 }),
      fireEvent.touchMove(rodape, { changedTouches: [{ clientX: 0, clientY: 100 }] }),
    ];
    expect(passaram()).toEqual([false, false]);
    Object.defineProperty(menu.querySelector("h2 + div")!, "scrollHeight", { value: 400 });
    expect(passaram()).toEqual([true, true]);
  });

  it("a busca vale para a lista que está à vista", async () => {
    renderizar(tela());
    await usuario.click(await screen.findByRole("button", { name: /^Buscar/ }));
    await usuario.type(screen.getByRole("searchbox"), "de");
    await abrirArquivadas();
    await waitFor(() => expect(nomes()).toEqual(ARQUIVADAS));
    await usuario.type(screen.getByRole("searchbox"), " al");
    expect(nomes()).toEqual([ANTIGA]);
  });

  it("sem nenhuma, diz o que aparece ali", async () => {
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens: [], proximo_cursor: null })));
    renderizar(tela());
    await screen.findByText("Suas conversas aparecem aqui.");
    await usuario.click(botao());
    expect(await screen.findByText("As conversas que você arquivar aparecem aqui.")).toBeInTheDocument();
  });

  it("mostrar mais antigas traz as arquivadas, e a falha dela não é a da lista principal", async () => {
    const todas = conversasDeExemplo(AGORA);
    let falha = true;
    servidor.use(
      http.get("*/v1/conversas", ({ request }) => {
        const busca = new URL(request.url).searchParams;
        const itens = todas.filter((c) => c.arquivada === (busca.get("arquivadas") === "true"));
        if (!busca.has("cursor")) return HttpResponse.json({ itens: itens.slice(0, 1), proximo_cursor: "1" });
        return falha ? erro(503) : HttpResponse.json({ itens: itens.slice(1), proximo_cursor: null });
      }),
    );
    renderizar(tela());
    await abrirArquivadas();
    await linkDe(ANTIGA);
    const maisAntigas = () => screen.getByRole("button", { name: "Mostrar mais antigas" });
    await usuario.click(maisAntigas());
    await waitFor(() => expect(maisAntigas()).toHaveAccessibleDescription(/^Não foi possível carregar/));
    await voltar();
    expect(maisAntigas()).not.toHaveAccessibleDescription();
    await usuario.click(botao());
    expect(maisAntigas()).toHaveAccessibleDescription(/^Não foi possível carregar/);
    falha = false;
    await usuario.click(maisAntigas());
    await waitFor(() => expect(nomes()).toEqual(ARQUIVADAS));
  });

  it("o nome novo e o desfazer da exclusão valem nela", async () => {
    renderizar(tela());
    await abrirArquivadas();
    await escolher(ANTIGA, "Renomear");
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Nome da conversa" })).toHaveFocus());
    await usuario.keyboard("Aluguéis de 2026{Enter}");
    expect(await linkDe("Aluguéis de 2026")).toHaveFocus();

    await escolher("Aluguéis de 2026", "Excluir");
    await usuario.click(await screen.findByRole("button", { name: "Excluir conversa" }));
    await waitFor(() => expect(nomes()).toEqual(ARQUIVADAS.slice(1)));
    const desfazer = await screen.findByRole("button", { name: "Desfazer" });
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await usuario.click(desfazer);
    expect(await linkDe("Aluguéis de 2026")).toHaveFocus();
    expect(nomes()).toEqual(["Aluguéis de 2026", ...ARQUIVADAS.slice(1)]);
  });

  it("desfazer com a outra lista à vista não põe a conversa nela, e o foco fica na lista", async () => {
    renderizar(tela());
    await abrirArquivadas();
    await escolher(ANTIGA, "Excluir");
    await usuario.click(await screen.findByRole("button", { name: "Excluir conversa" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await voltar();
    expect(aviso(ANTIGA)).toBeInTheDocument();
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    await waitFor(semAviso);
    expect(lista()).toHaveFocus();
    expect(nomes()).not.toContain(ANTIGA);
    await usuario.click(botao());
    await waitFor(() => expect(nomes()).toEqual(ARQUIVADAS));
  });

  it("começar uma conversa nova volta para a lista principal", async () => {
    renderizar(tela());
    await abrirArquivadas();
    await usuario.keyboard("{Control>}{Shift>}o{/Shift}{/Control}");
    expect(lista()).toHaveAccessibleName("Conversas");
    expect(router.push).toHaveBeenCalledWith("/");
  });

  it("a primeira pergunta volta para a principal na hora, e depois a pessoa escolhe o que vê", async () => {
    const soltar = segurarOChat();
    renderizar(tela({ conversa: <TelaNovaConversa hora={9} /> }));
    await abrirArquivadas();
    await usuario.type(screen.getByRole("textbox", { name: "Pergunta" }), "Quais são os imóveis?{Enter}");
    expect(lista()).toHaveAccessibleName("Conversas");
    await usuario.click(botao());
    soltar();
    await waitFor(() => expect(router.replace).toHaveBeenCalled());
    expect(lista()).toHaveAccessibleName("Conversas arquivadas");
    await usuario.click(botao());
    expect(nomes()[0]).toBe("Quais são os imóveis");
  });
});

describe("a tela da conversa arquivada", () => {
  const abrir = async (nome: string) => {
    const { id } = conversasDeExemplo(AGORA).find(({ titulo }) => titulo === nome)!;
    renderizar(tela({ conversa: <TelaConversa id={id} /> }));
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(new RegExp(`^${nome}$`));
    return within(screen.getByRole("banner")).queryByText("Arquivada");
  };

  it("diz que ela está arquivada, fora do título", async () => {
    expect(await abrir(ANTIGA)).toBeInTheDocument();
  });

  it("a que não está não diz nada", async () => {
    expect(await abrir(NOME)).not.toBeInTheDocument();
  });
});
