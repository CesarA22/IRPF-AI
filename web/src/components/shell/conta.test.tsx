import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { USUARIO_MOCK } from "../../../mocks/handlers.ts";
import { irParaLogin } from "@/lib/api/cliente";
import { renderizar } from "@/test/render";
import { servidor } from "@/test/servidor";
import { Conta } from "./conta";

vi.mock("@/lib/api/cliente", async (original) => ({
  ...(await original<typeof import("@/lib/api/cliente")>()),
  irParaLogin: vi.fn(),
}));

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
  it("mostra o usuário e, ao sair com sucesso, leva ao login", async () => {
    renderizar(<Conta />);
    expect(await screen.findByText(USUARIO_MOCK)).toBeInTheDocument();

    await clicarEmSair();
    await vi.waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel")],
    ["a rede cai", () => HttpResponse.error()],
  ])("quando %s, avisa que a sessão pode continuar ativa e não vai ao login", async (_caso, falha) => {
    saidaResponde(falha);
    renderizar(<Conta />);

    await clicarEmSair();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Não foi possível sair. A sessão pode continuar ativa neste navegador.",
    );
    expect(irParaLogin).not.toHaveBeenCalled();
    // Continua logado na tela: o usuário e o botão de sair seguem lá.
    expect(screen.getByText(USUARIO_MOCK)).toBeInTheDocument();
  });

  it("deixa tentar de novo, e a segunda tentativa conclui a saída", async () => {
    saidaResponde(() => erroDaApi(503, "api_indisponivel"));
    renderizar(<Conta />);
    await clicarEmSair();

    await userEvent.click(await screen.findByRole("button", { name: "Tentar de novo" }));
    await vi.waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("se a sessão já tinha acabado no servidor (401), a saída está feita", async () => {
    saidaResponde(() => erroDaApi(401, "sessao_necessaria"));
    renderizar(<Conta />);

    await clicarEmSair();
    await vi.waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
