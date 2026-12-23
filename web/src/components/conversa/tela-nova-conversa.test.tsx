import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ContextoDoShell } from "@/components/shell/contexto";
import { lerSessao } from "@/lib/api/cliente";
import { segurarOChat, turnosEnviados } from "@/test/chat";
import { renderizar } from "@/test/render";
import { handlers, servidor } from "@/test/servidor";
import { TelaNovaConversa } from "./tela-nova-conversa";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

beforeEach(async () => {
  router.replace.mockReset();
  // Como no app: a sessão é lida ao abrir, e o token de CSRF já está à mão no primeiro envio.
  await lerSessao();
});

const noShell = (elemento: ReactElement) =>
  renderizar(
    <ContextoDoShell value={{ lateralAberta: true, alternarLateral: vi.fn(), abrirMenu: vi.fn() }}>
      {elemento}
    </ContextoDoShell>,
  );

const PERGUNTA = "Quais são os cinco dossiês mais complexos?";
const DA_CONVERSA = /^\/conversas\/[0-9a-f]{32}$/;
const campo = () => screen.getByLabelText("Pergunta");
const botao = () => screen.getByRole("button", { name: "Enviar pergunta" });
const COM_FOLGA = { timeout: 4000 };

/** A API recusa o próximo envio, uma vez só. */
const recusarUmaVez = (status: number, code: string, cabecalhos: Record<string, string> = {}) =>
  servidor.use(
    http.post(
      "*/v1/chat",
      () =>
        HttpResponse.json(
          { error: { code, message: "Recusado.", request_id: "req-teste" } },
          { status, headers: cabecalhos },
        ),
      { once: true },
    ),
  );

// Sem pausa entre as teclas: em máquina carregada, a pausa padrão estoura o prazo do teste.
const teclado = userEvent.setup({ delay: null });

describe("TelaNovaConversa", () => {
  it("Enter envia a primeira pergunta e leva à conversa criada, uma vez só", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    const soltar = segurarOChat();
    noShell(<TelaNovaConversa />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);

    // Enquanto a API não devolve a conversa, a pergunta fica no campo e o andamento aparece.
    expect(campo()).toHaveValue(PERGUNTA);
    expect(botao()).toBeDisabled();
    expect(screen.getByRole("status", { name: "Andamento da resposta" })).toHaveTextContent(
      "Enviando a pergunta",
    );
    expect(router.replace).not.toHaveBeenCalled();

    soltar();
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(router.replace).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(DA_CONVERSA));
    // O turno segue até o fim, e a tela não navega de novo nem volta a aceitar o envio.
    await new Promise((resolver) => setTimeout(resolver, 300));
    expect(router.replace).toHaveBeenCalledTimes(1);
    expect(botao()).toBeDisabled();
  });

  it("o botão envia do mesmo jeito", async () => {
    noShell(<TelaNovaConversa />);
    await teclado.click(screen.getByRole("button", { name: PERGUNTA }));
    await teclado.click(botao());

    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(router.replace).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(DA_CONVERSA));
  });

  it("Enter durante o envio não manda a pergunta outra vez", async () => {
    const enviados = turnosEnviados();
    const soltar = segurarOChat();
    noShell(<TelaNovaConversa />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}{Enter}`);
    await teclado.click(botao());

    soltar();
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(enviados).toHaveLength(1);
  });

  it("se a API recusa, a pergunta continua no campo com o motivo, e enviar de novo usa o mesmo turno", async () => {
    recusarUmaVez(503, "servico_indisponivel");
    const enviados = turnosEnviados();
    noShell(<TelaNovaConversa />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Não foi possível enviar a pergunta. Envie de novo.",
    );
    expect(campo()).toHaveValue(PERGUNTA);
    expect(botao()).toBeEnabled();
    expect(router.replace).not.toHaveBeenCalled();

    await teclado.click(botao());
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(enviados).toHaveLength(2);
    expect(enviados[1]).toBe(enviados[0]);
  });

  it("pergunta reescrita depois da falha vai como um turno novo", async () => {
    recusarUmaVez(503, "servico_indisponivel");
    const enviados = turnosEnviados();
    noShell(<TelaNovaConversa />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);
    await screen.findByRole("alert");

    await teclado.type(campo(), " E os mais simples?{Enter}");
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(enviados).toHaveLength(2);
    expect(enviados[1]).not.toBe(enviados[0]);
  });

  it("limite de pedidos: diz quanto esperar", async () => {
    recusarUmaVez(429, "limite_excedido", { "Retry-After": "30" });
    noShell(<TelaNovaConversa />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Muitas perguntas em pouco tempo. Envie de novo em 30 s.",
    );
  });
});
