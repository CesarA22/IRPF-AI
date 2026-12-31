/** O app com a barra lateral, e o que os testes fazem e procuram nela. */
import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { expect, onTestFinished, vi } from "vitest";
import { BarraSuperior } from "@/components/shell/barra-superior";
import { Shell } from "@/components/shell/shell";
import { servidor } from "./servidor";

/** Com relógio falso: nem o clique nem a tecla esperam por ele. */
export const usuario = userEvent.setup({ delay: null });
export const passar = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

/** O app em volta de uma tela: a barra lateral, o menu do celular e o que abre por cima deles. */
export const tela = ({ conversa = <BarraSuperior /> }: { conversa?: ReactNode } = {}) => (
  <Shell>{conversa}</Shell>
);

/** Deixa o teste mudar a largura da janela: larga, com a barra fixa, ou estreita, com o menu. */
export function controlarLargura(): (larga: boolean) => void {
  let larga = true;
  const ouvintes = new Set<() => void>();
  const espiao = vi.spyOn(window, "matchMedia").mockImplementation(
    (media) =>
      ({
        get matches() {
          return larga;
        },
        media,
        addEventListener: (_: string, avisar: () => void) => ouvintes.add(avisar),
        removeEventListener: (_: string, avisar: () => void) => ouvintes.delete(avisar),
      }) as unknown as MediaQueryList,
  );
  onTestFinished(() => espiao.mockRestore());
  return (nova) =>
    act(() => {
      larga = nova;
      for (const avisar of [...ouvintes]) avisar();
    });
}

/**
 * Como no navegador, o que fecha dentro de `raiz` continua na página, e com o foco, enquanto a animação de
 * saída corre. Aqui ela só termina quando o teste chama a função devolvida.
 */
export function comAnimacaoDeSaida(raiz: string): () => void {
  const deVerdade = window.getComputedStyle.bind(window);
  const espiao = vi.spyOn(window, "getComputedStyle").mockImplementation((elemento, pseudo) => {
    const saindo = () => elemento.matches('[data-state="closed"]') && elemento.closest(raiz) !== null;
    return Object.defineProperty(deVerdade(elemento, pseudo), "animationName", {
      get: () => (saindo() ? "saida" : "none"),
    });
  });
  onTestFinished(() => espiao.mockRestore());
  vi.stubGlobal("CSS", { escape: (texto: string) => texto });
  onTestFinished(() => void vi.unstubAllGlobals());
  return () =>
    act(() => {
      for (const elemento of document.querySelectorAll('[data-state="closed"]'))
        elemento.dispatchEvent(Object.assign(new Event("animationend"), { animationName: "saida" }));
    });
}

/** A lista à vista: a principal ou a das arquivadas. */
export const lista = () => screen.getByRole("navigation", { name: /^Conversas/ });
export const nomes = () =>
  within(lista())
    .queryAllByRole("link")
    .map((link) => link.textContent);
export const linkDe = (nome: string) => within(lista()).findByRole("link", { name: nome });
export const opcoesDe = (nome: string) => screen.getByRole("button", { name: `Opções de ${nome}` });
/** O aviso da conversa que saiu: o desta, ou o único que há. */
export const aviso = (nome = "") => screen.getByRole("group", { name: (dito) => dito.endsWith(nome) });
export const semAviso = () => expect(screen.queryByRole("group")).not.toBeInTheDocument();

/** Os pedidos que mudam algo, na ordem. */
export function anotarPedidos(): string[] {
  const pedidos: string[] = [];
  servidor.events.on("request:start", ({ request }) => {
    if (request.method !== "GET") pedidos.push(`${request.method} ${new URL(request.url).pathname}`);
  });
  return pedidos;
}

export const erro = (status: number, code = "erro_interno") =>
  HttpResponse.json({ error: { code, message: "x" } }, { status });

/** Prende a resposta desta rota até o teste soltar. */
export function segurar(metodo: "delete" | "patch" | "post" | "get", caminho: string): () => void {
  let soltar = () => {};
  const solto = new Promise<void>((resolver) => (soltar = resolver));
  servidor.use(
    http[metodo](caminho, async () => {
      await solto;
      return undefined; // segue para o handler padrão
    }),
  );
  return () => soltar();
}
