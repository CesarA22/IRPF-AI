import { onlineManager } from "@tanstack/react-query";
import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { NOME_MOCK } from "../../../mocks/handlers.ts";
import { irParaLogin } from "@/lib/api/cliente";
import { NA_TELA, ouvirAnuncios, renderizar } from "@/test/render";
import { servidor } from "@/test/servidor";
import { Conta } from "./conta";

vi.mock("@/lib/api/cliente", async (original) => ({
  ...(await original<typeof import("@/lib/api/cliente")>()),
  irParaLogin: vi.fn(),
}));

const FALHOU = "Não foi possível sair. A sessão pode continuar ativa neste navegador.";

const erroDaApi = (status: number, code: string) =>
  HttpResponse.json({ error: { code, message: "x", request_id: "req-1" } }, { status });

/** Faz o DELETE /v1/sessao responder com cada resposta da fila, na ordem. */
function saidaResponde(...respostas: (() => Response)[]) {
  servidor.use(
    http.delete("*/v1/sessao", () => (respostas.shift() ?? (() => new Response(null, { status: 204 })))()),
  );
}

async function clicarEmSair() {
  await userEvent.click(await screen.findByRole("button", { name: "Sair" }));
}

beforeEach(() => vi.mocked(irParaLogin).mockClear());

describe("Conta", () => {
  it("mostra o nome da pessoa e, ao sair com sucesso, leva ao login", async () => {
    renderizar(<Conta />);
    expect(await screen.findByText(NOME_MOCK)).toBeInTheDocument();
    expect(screen.getByText("H")).toHaveAttribute("aria-hidden");

    await clicarEmSair();
    await vi.waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
    expect(screen.queryByText(FALHOU)).not.toBeInTheDocument();
  });

  it.each([
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel")],
    ["a rede cai", () => HttpResponse.error()],
  ])("quando %s, avisa que a sessão pode continuar ativa e não vai ao login", async (_caso, falha) => {
    saidaResponde(falha);
    renderizar(<Conta />);

    await clicarEmSair();
    expect(await screen.findByText(FALHOU, NA_TELA)).toBeInTheDocument();
    expect(irParaLogin).not.toHaveBeenCalled();
    // Continua logado na tela: o nome e o botão de sair seguem lá.
    expect(screen.getByText(NOME_MOCK)).toBeInTheDocument();
  });

  it("sem ter lido a sessão, ainda dá para sair quando a API volta", async () => {
    servidor.use(http.get("*/v1/sessao", () => erroDaApi(503, "api_indisponivel"), { once: true }));
    const { container } = renderizar(<Conta />);
    expect(container.querySelector(".animate-pulse-soft")).toBeInTheDocument();
    await clicarEmSair();
    expect(screen.getByText("Sua conta")).toBeInTheDocument();
    expect(container.querySelector(".animate-pulse-soft")).not.toBeInTheDocument();
    await vi.waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("deixa tentar de novo, e a segunda tentativa conclui a saída", async () => {
    saidaResponde(() => erroDaApi(503, "api_indisponivel"));
    renderizar(<Conta />);
    await clicarEmSair();

    await userEvent.click(await screen.findByRole("button", { name: "Tentar de novo" }));
    await vi.waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("cada saída que falha é dita uma vez, também com o menu fechado antes da resposta", async () => {
    const falha = () => erroDaApi(503, "api_indisponivel");
    saidaResponde(falha, falha);
    const { rerender } = renderizar(<Conta />);
    await screen.findByText(NOME_MOCK);
    const ouvidos = ouvirAnuncios();
    await clicarEmSair();
    await vi.waitFor(() => expect(ouvidos).toEqual([FALHOU]));
    // O texto continua na tela enquanto a nova tentativa corre: parado, ele não diz que ela também falhou.
    const tentar = screen.getByRole("button", { name: "Tentar de novo" });
    expect(tentar).toHaveAccessibleDescription(FALHOU);
    await userEvent.click(tentar);
    await vi.waitFor(() => expect(ouvidos).toEqual([FALHOU, FALHOU]));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    let responder = () => undefined as void;
    const espera = new Promise<void>((resolver) => (responder = resolver));
    servidor.use(http.delete("*/v1/sessao", () => espera.then(falha)));
    await clicarEmSair();
    rerender(<></>);
    responder();
    await vi.waitFor(() => expect(ouvidos).toEqual([FALHOU, FALHOU, FALHOU]));
    expect(irParaLogin).not.toHaveBeenCalled();
  });

  it.each([
    ["com rede", true],
    ["sem rede", false],
  ])("pedida duas vezes antes de a tela mudar, %s, é uma tentativa só", async (_caso, comRede) => {
    onTestFinished(() => onlineManager.setOnline(true));
    const resposta = Promise.withResolvers<void>();
    let pedidas = 0;
    servidor.use(
      http.delete("*/v1/sessao", () => {
        pedidas += 1;
        return resposta.promise.then(() => erroDaApi(503, "api_indisponivel"));
      }),
    );
    renderizar(<Conta />);
    const botao = await screen.findByRole("button", { name: "Sair" });
    const ouvidos = ouvirAnuncios();
    onlineManager.setOnline(comRede);
    act(() => {
      botao.click();
      botao.click();
    });
    await vi.waitFor(() => expect(botao).toBeDisabled());
    act(() => onlineManager.setOnline(true));
    resposta.resolve();
    await screen.findByText(FALHOU, NA_TELA);
    expect(ouvidos).toEqual([FALHOU]);
    expect(pedidas).toBe(1);
  });

  it("a saída que falhou no menu aparece nele quando reabre, e também na barra", async () => {
    saidaResponde(() => erroDaApi(503, "api_indisponivel"));
    const contas = (comMenu: boolean) => (
      <>
        <Conta />
        {comMenu ? <Conta /> : null}
      </>
    );
    const { rerender } = renderizar(contas(true));
    await userEvent.click((await screen.findAllByRole("button", { name: "Sair" }))[1]!);
    await vi.waitFor(() => expect(screen.getAllByText(FALHOU, NA_TELA)).toHaveLength(2));
    rerender(contas(false));
    expect(screen.getAllByText(FALHOU, NA_TELA)).toHaveLength(1);
    rerender(contas(true));
    expect(screen.getAllByText(FALHOU, NA_TELA)).toHaveLength(2);
  });

  it("se a sessão já tinha acabado no servidor (401), a saída está feita", async () => {
    saidaResponde(() => erroDaApi(401, "sessao_necessaria"));
    renderizar(<Conta />);

    await clicarEmSair();
    await vi.waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
    expect(screen.queryByText(FALHOU)).not.toBeInTheDocument();
  });
});
