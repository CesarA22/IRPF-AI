import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, ID_DEMO, ID_ERRO } from "../../../mocks/dados.ts";
import { ContextoDoShell } from "@/components/shell/contexto";
import { renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";
import { TelaConversa } from "./tela-conversa";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const noShell = (elemento: ReactElement) =>
  renderizar(
    <ContextoDoShell value={{ lateralAberta: true, alternarLateral: vi.fn(), abrirMenu: vi.fn() }}>
      {elemento}
    </ContextoDoShell>,
  );

const painel = () => screen.getByRole("complementary", { name: "Fontes da resposta", hidden: true });

describe("TelaConversa", () => {
  it("carrega a conversa: esqueleto, depois título, pergunta e resposta", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    expect(screen.getByRole("status", { name: "Carregando conversa" })).toBeInTheDocument();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" }),
    ).toBeVisible();
    expect(
      screen.getByText("Quais tipos de ativo existem e quais contribuintes os usam?"),
    ).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Resposta do assistente" })).toBeInTheDocument();
    expect(painel()).toHaveAttribute("inert");
  });

  it("com a conversa que veio do servidor, mostra o conteúdo de imediato, sem esqueleto", () => {
    noShell(<TelaConversa id={ID_DEMO} inicial={conversaDeExemplo(ID_DEMO, AGORA)} />);

    expect(screen.queryByRole("status", { name: "Carregando conversa" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" })).toBeVisible();
    expect(screen.getByRole("article", { name: "Resposta do assistente" })).toBeInTheDocument();
  });

  it("abre o painel na fonte clicada e fecha pelo botão", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    const imovel = (await screen.findByText(/«Imóvel»/)).closest("li")!;
    await userEvent.click(within(imovel).getByRole("button", { name: /^Fonte 3/ }));

    expect(painel()).not.toHaveAttribute("inert");
    const fontes = within(painel()).getAllByRole("listitem");
    expect(fontes).toHaveLength(9);
    const emFoco = fontes.filter((fonte) => fonte.getAttribute("aria-current") === "true");
    expect(emFoco).toHaveLength(1);
    expect(within(emFoco[0]!).getByRole("heading", { name: "Imóvel" })).toBeInTheDocument();
    expect(within(emFoco[0]!).getByText("TI-IMOVEL")).toBeInTheDocument();

    await userEvent.click(within(painel()).getByRole("button", { name: "Fechar fontes" }));
    expect(painel()).toHaveAttribute("inert");
  });

  it("alterna o painel pelo botão Fontes, que reflete o estado", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    const botao = await screen.findByRole("button", { name: "Fontes" });
    expect(botao).toHaveAttribute("aria-pressed", "false");

    await userEvent.click(botao);
    expect(botao).toHaveAttribute("aria-pressed", "true");
    expect(painel()).not.toHaveAttribute("inert");

    await userEvent.click(botao);
    expect(botao).toHaveAttribute("aria-pressed", "false");
  });

  it("sinaliza a fonte proposta no painel", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    await userEvent.click(await screen.findByRole("button", { name: "Fontes" }));
    const cripto = within(painel()).getByRole("heading", { name: "Criptoativo" }).closest("li")!;
    expect(within(cripto).getByText("proposto")).toBeInTheDocument();
    expect(within(cripto).getByText("llm")).toBeInTheDocument();
  });

  it("mostra a pergunta que ficou sem resposta, sem botão de fontes", async () => {
    noShell(<TelaConversa id={ID_ERRO} />);
    expect(await screen.findByText(/O serviço de IA está indisponível no momento\./)).toHaveAttribute(
      "role",
      "status",
    );
    expect(screen.queryByRole("button", { name: "Fontes" })).not.toBeInTheDocument();
  });

  it("explica quando a conversa não existe", async () => {
    noShell(<TelaConversa id={"0".repeat(32)} />);
    expect(await screen.findByRole("heading", { name: "Conversa não encontrada" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Nova conversa" })).toHaveAttribute("href", "/");
  });

  it("oferece nova tentativa quando a API falha", async () => {
    let falhar = true;
    servidor.use(
      http.get("*/v1/conversas/:id", () => {
        if (falhar)
          return HttpResponse.json({ error: { code: "erro_interno", message: "x" } }, { status: 500 });
        return undefined; // segue para o handler padrão
      }),
    );
    noShell(<TelaConversa id={ID_DEMO} />);
    expect(
      await screen.findByRole("heading", { name: "Não foi possível carregar a conversa" }),
    ).toBeInTheDocument();

    falhar = false;
    await userEvent.click(screen.getByRole("button", { name: "Tentar de novo" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" }),
    ).toBeVisible();
  });
});
