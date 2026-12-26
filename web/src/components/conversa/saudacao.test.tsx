import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { lerSessao } from "@/lib/api/cliente";
import { renderizar } from "@/test/render";
import { servidor } from "@/test/servidor";
import { Saudacao } from "./saudacao";

/** O relógio do navegador. O resto do tempo corre normal. */
const as = (hora: number, minuto = 0) => vi.setSystemTime(new Date(2026, 11, 26, hora, minuto));

/** A leitura da sessão espera `responder`, que diz o nome da conta, ou `null` para a API falhar. */
async function segurarASessao(): Promise<(nome: string | null) => void> {
  const sessao = await lerSessao();
  const { promise, resolve } = Promise.withResolvers<string | null>();
  servidor.use(
    http.get("*/v1/sessao", async () => {
      const nome = await promise;
      return nome === null ? new HttpResponse(null, { status: 503 }) : HttpResponse.json({ ...sessao, nome });
    }),
  );
  return resolve;
}

/** Em máquina carregada, a primeira resposta do arquivo passa de um segundo. */
const COM_FOLGA = { timeout: 4000 };
const frase = () => screen.getByRole("heading").textContent;
const simbolo = () => screen.getByRole("heading").querySelector("svg");
const tela = (hora: number) => (
  <h1>
    <Saudacao horaDoServidor={hora} />
  </h1>
);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  as(14, 30);
});
afterEach(() => {
  vi.useRealTimers();
});

describe("Saudacao", () => {
  it("cumprimenta pela hora do navegador, e termina com o nome e o símbolo quando a sessão responde", async () => {
    const responder = await segurarASessao();
    renderizar(tela(3));
    expect(frase()).toBe("Boa tarde");
    expect(simbolo()).toBeNull();

    responder("Helena Prado");
    await waitFor(() => expect(frase()).toBe("Boa tarde, Helena. "), COM_FOLGA);
    expect(simbolo()).toHaveAttribute("aria-hidden", "true");
    for (const quemChega of [simbolo(), screen.getByText(", Helena")])
      expect(quemChega).toHaveClass("animate-fade-in");
  });

  it.each([
    ["a API falha", null],
    ["a conta não tem nome", " "],
  ])("quando %s, a frase termina sem o nome", async (_, resposta) => {
    const responder = await segurarASessao();
    renderizar(tela(14));
    responder(resposta);
    await waitFor(() => expect(simbolo()).not.toBeNull(), COM_FOLGA);
    expect(frase()).toBe("Boa tarde. ");
  });

  it("na volta à tela, com o nome já à mão, a frase aparece inteira e nada anima", async () => {
    const { rerender } = renderizar(tela(14));
    await waitFor(() => expect(frase()).toBe("Boa tarde, Helena. "), COM_FOLGA);
    rerender(<p>outra tela</p>);
    rerender(tela(14));
    expect(frase()).toBe("Boa tarde, Helena. ");
    expect(document.querySelector(".animate-fade-in")).toBeNull();
  });

  it("muda quando a hora vira, com a tela aberta", () => {
    vi.useRealTimers();
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    as(11, 59);
    renderizar(tela(11));
    expect(frase()).toMatch(/^Bom dia/);
    act(() => vi.advanceTimersByTime(60_000));
    expect(frase()).toMatch(/^Boa tarde/);
  });

  it("no HTML vale a hora do servidor, e a do navegador entra depois da hidratação, sem erro", async () => {
    const noHtml = <QueryClientProvider client={new QueryClient()}>{tela(8)}</QueryClientProvider>;
    const caixa = document.createElement("div");
    caixa.innerHTML = renderToString(noHtml);
    expect(caixa).toHaveTextContent(/^Bom dia$/);

    document.body.append(caixa);
    const erros = vi.fn();
    const raiz = await act(async () => hydrateRoot(caixa, noHtml, { onRecoverableError: erros }));
    expect(caixa).toHaveTextContent(/^Boa tarde/);
    expect(erros).not.toHaveBeenCalled();
    act(() => raiz.unmount());
    caixa.remove();
  });
});
