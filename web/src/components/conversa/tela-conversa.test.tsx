import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, ID_DEMO, ID_ERRO } from "../../../mocks/dados.ts";
import { ContextoDoShell } from "@/components/shell/contexto";
import { segurarOChat } from "@/test/chat";
import { renderizar } from "@/test/render";
import { AGORA, handlers, servidor } from "@/test/servidor";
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
    const imovel = (await screen.findByText(/“Imóvel”/)).closest("li")!;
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

// Sem pausa entre as teclas: em máquina carregada, a pausa padrão estoura o prazo do teste.
const teclado = userEvent.setup({ delay: null });

describe("TelaConversa: enviar uma pergunta", () => {
  const SEGUNDA = "E quais itens estão sem documento?";
  const campo = () => screen.getByLabelText("Pergunta");
  const botao = () => screen.getByRole("button", { name: "Enviar pergunta" });
  const respostas = () => screen.queryAllByRole("article", { name: "Resposta do assistente" });
  const andamento = () => screen.getByRole("status", { name: "Andamento da resposta" });
  const COM_FOLGA = { timeout: 4000 };

  /** A conversa de exemplo aberta, com o chat preso até o teste soltar. */
  async function aberta(): Promise<() => void> {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    const soltar = segurarOChat();
    noShell(<TelaConversa id={ID_DEMO} />);
    await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
    expect(respostas()).toHaveLength(1);
    return soltar;
  }

  it("Enter: a pergunta entra na conversa na hora, o andamento aparece e a resposta chega", async () => {
    const soltar = await aberta();
    expect(andamento()).toBeEmptyDOMElement();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);

    expect(screen.getByText(SEGUNDA)).toBeInTheDocument();
    expect(campo()).toHaveValue("");
    expect(andamento()).toHaveTextContent("Enviando a pergunta");

    soltar();
    // Antes de a verificação terminar aparece só a etapa: nenhum texto de resposta.
    await waitFor(() => {
      expect(andamento()).toHaveTextContent("Verificando as fontes");
      expect(respostas()).toHaveLength(1);
    }, COM_FOLGA);

    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    expect(andamento()).toBeEmptyDOMElement();
    // A pergunta aparece uma vez só.
    expect(screen.getAllByText(SEGUNDA)).toHaveLength(1);
  });

  it("o botão envia do mesmo jeito", async () => {
    const soltar = await aberta();
    await teclado.type(campo(), SEGUNDA);
    await teclado.click(botao());

    expect(screen.getByText(SEGUNDA)).toBeInTheDocument();
    expect(campo()).toHaveValue("");
    soltar();
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
  });

  it("com uma resposta em andamento, dá para escrever a próxima, mas ela só sai depois", async () => {
    const soltar = await aberta();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);
    await teclado.type(campo(), "E os imóveis?{Enter}");

    expect(campo()).toHaveValue("E os imóveis?");
    expect(botao()).toBeDisabled();
    // Só no campo: a pergunta ainda não entrou na conversa.
    expect(screen.queryByText("E os imóveis?", { ignore: "textarea" })).not.toBeInTheDocument();

    soltar();
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    expect(botao()).toBeEnabled();
    await teclado.click(botao());
    expect(screen.getByText("E os imóveis?", { ignore: "textarea" })).toBeInTheDocument();
    await waitFor(() => expect(respostas()).toHaveLength(3), COM_FOLGA);
  });

  it("a pergunta enviada sobe para o alto da área de leitura", async () => {
    await aberta();
    const rolar = vi.spyOn(Element.prototype, "scrollIntoView");
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);

    await waitFor(() => expect(rolar).toHaveBeenCalledWith({ block: "start" }));
    expect(rolar.mock.contexts[0]).toContainElement(screen.getByText(SEGUNDA));
    rolar.mockRestore();
  });

  it("serviço de IA fora do ar: a pergunta fica na conversa com o motivo, e o campo volta a enviar", async () => {
    const soltar = await aberta();
    soltar();
    await teclado.type(campo(), "E agora? #llm_indisponivel{Enter}");

    expect(await screen.findByText(/O serviço de IA está indisponível no momento\./)).toBeInTheDocument();
    expect(andamento()).toBeEmptyDOMElement();
    expect(respostas()).toHaveLength(1);
    await teclado.type(campo(), SEGUNDA);
    expect(botao()).toBeEnabled();
  });
});
