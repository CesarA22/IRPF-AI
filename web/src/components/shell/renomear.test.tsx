import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversasDeExemplo } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import type { PaginaConversas } from "@/lib/api/tipos";
import { ouvirAnuncios, renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";
import { ListaConversas } from "./lista-conversas";

vi.mock("next/navigation", () => ({ useParams: () => ({}) }));
vi.mock("@/lib/api/cliente", async (original) => ({
  ...(await original<typeof import("@/lib/api/cliente")>()),
  irParaLogin: vi.fn(),
}));

const NOME = "Tipos de ativo por contribuinte";
const FALHOU = "Não foi possível confirmar o novo nome. Tente de novo.";

beforeEach(() => {
  vi.mocked(irParaLogin).mockClear();
  definirCsrf(CSRF_MOCK);
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(AGORA);
});

const campo = () => screen.getByRole("textbox", { name: "Nome da conversa" });
const linkDe = (nome: string) => screen.findByRole("link", { name: nome });

/** Os nomes que chegaram à API, na ordem. */
function anotarPedidos(): unknown[] {
  const pedidos: unknown[] = [];
  servidor.events.on("request:start", ({ request }) => {
    if (request.method === "PATCH")
      void request
        .clone()
        .json()
        .then((corpo) => pedidos.push(corpo));
  });
  return pedidos;
}

/** A API só responde quando o teste mandar. */
function segurar() {
  let soltar = () => undefined as void;
  const espera = new Promise<void>((resolver) => (soltar = resolver));
  servidor.use(
    http.patch("*/v1/conversas/:id", async () => {
      await espera;
      return undefined;
    }),
  );
  return () => soltar();
}

const recusar = (status: number, code: string) =>
  http.patch("*/v1/conversas/:id", () => HttpResponse.json({ error: { code, message: "x" } }, { status }));

async function pedirNome(nome: string) {
  await linkDe(nome);
  await userEvent.click(screen.getByRole("button", { name: `Opções de ${nome}` }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Renomear" }));
  await waitFor(() => expect(campo()).toHaveFocus());
}

async function abrirCampo(nome = NOME, filtro = "") {
  const tela = renderizar(<ListaConversas aoNavegar={vi.fn()} filtro={filtro} />);
  await pedirNome(nome);
  return tela;
}

describe("renomear a conversa na lista", () => {
  it("abre o campo com o nome selecionado; Enter grava, e o foco vai para a conversa", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    const ouvidos = ouvirAnuncios();
    const selecao = campo() as HTMLInputElement;
    expect([selecao.value, selecao.selectionStart, selecao.selectionEnd]).toEqual([NOME, 0, NOME.length]);

    await userEvent.keyboard("  Ativos por titular {Enter}");
    expect(await linkDe("Ativos por titular")).toHaveFocus();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
    expect(ouvidos).toEqual(["Conversa renomeada."]);
  });

  it("funciona só com o teclado, e o Esc no menu devolve o foco ao botão de opções", async () => {
    renderizar(<ListaConversas aoNavegar={vi.fn()} filtro="" />);
    (await linkDe(NOME)).focus();
    await userEvent.tab();
    const opcoes = screen.getByRole("button", { name: `Opções de ${NOME}` });
    expect(opcoes).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByRole("menuitem", { name: "Renomear" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(opcoes).toHaveFocus());

    await userEvent.keyboard("{Enter}");
    await screen.findByRole("menu");
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(campo()).toHaveFocus());
  });

  it("a lista só muda com a resposta, e o nome que fica é o que a API devolveu", async () => {
    const soltar = segurar();
    const { container } = await abrirCampo();
    await userEvent.keyboard("Dossiê 529.982.247-25{Enter}");
    await waitFor(() => expect(campo()).toHaveAttribute("readonly"));
    expect(campo()).toHaveAttribute("aria-busy", "true");
    await userEvent.keyboard("{Escape}");
    expect(campo()).toHaveValue("Dossiê 529.982.247-25");

    soltar();
    expect(await linkDe("Dossiê [CPF]")).toHaveFocus();
    expect(container.innerHTML).not.toMatch(/529|cpf:/);
  });

  it("com o pedido em curso, Enter e sair do campo não pedem de novo", async () => {
    const pedidos = anotarPedidos();
    const soltar = segurar();
    await abrirCampo();
    await userEvent.keyboard("Ativos por titular{Enter}");
    await waitFor(() => expect(campo()).toHaveAttribute("readonly"));
    await userEvent.keyboard("{Enter}");
    await userEvent.tab();
    soltar();
    await linkDe("Ativos por titular");
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
  });

  it("o pseudônimo de um CPF aparece no campo como na lista", async () => {
    const itens = [{ ...conversasDeExemplo(AGORA)[0]!, titulo: `Dossiê <cpf:${"ab12".repeat(16)}>` }];
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
    await abrirCampo("Dossiê [CPF]");
    expect(campo()).toHaveValue("Dossiê [CPF]");
  });

  it("Esc desiste, sem pedido, e o foco volta à conversa", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await userEvent.keyboard("Outro nome");
    // O Esc que só cancela a composição de um acento não é desistir.
    fireEvent.keyDown(campo(), { key: "Escape", isComposing: true });
    expect(campo()).toHaveValue("Outro nome");
    await userEvent.keyboard("{Escape}");
    expect(await linkDe(NOME)).toHaveFocus();
    expect(pedidos).toEqual([]);
  });

  it.each([
    ["vazio", "{Backspace}"],
    ["em branco", "   "],
    ["igual ao que era", NOME],
  ])("nome %s: fecha sem pedido", async (_, texto) => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await userEvent.keyboard(`${texto}{Enter}`);
    expect(await linkDe(NOME)).toHaveFocus();
    expect(pedidos).toEqual([]);
  });

  it("sair do campo grava, e o foco fica onde a pessoa o pôs", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await userEvent.keyboard("Ativos por titular");
    await userEvent.tab();
    const seguinte = screen.getByRole("link", { name: "Cálculo do imposto devido" });
    expect(seguinte).toHaveFocus();
    await linkDe("Ativos por titular");
    expect(seguinte).toHaveFocus();
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
  });

  it("trocar de janela não grava: o campo espera a volta", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await userEvent.keyboard("Ativos por");
    // O blur da janela chega ao campo, que continua sendo o elemento ativo da página.
    fireEvent.blur(campo());
    await userEvent.keyboard(" titular{Enter}");
    await linkDe("Ativos por titular");
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
  });

  it("a falha aparece sob o campo, com o texto de pé; sair não repete o pedido, e Enter repete", async () => {
    const pedidos = anotarPedidos();
    servidor.use(recusar(500, "erro_interno"));
    await abrirCampo();
    await userEvent.keyboard("Ativos por titular{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(FALHOU);
    expect(campo()).toHaveFocus();
    expect(campo()).toHaveAccessibleDescription(FALHOU);
    expect(campo()).toBeInvalid();

    await userEvent.tab();
    await userEvent.click(campo());
    expect(campo()).toHaveValue("Ativos por titular");
    expect(pedidos).toHaveLength(1);

    servidor.resetHandlers();
    await userEvent.keyboard("{Enter}");
    await linkDe("Ativos por titular");
    expect(pedidos).toHaveLength(2);
  });

  it("escrever de novo tira o aviso da falha", async () => {
    servidor.use(recusar(500, "erro_interno"));
    await abrirCampo();
    await userEvent.keyboard("Ativos{Enter}");
    await screen.findByRole("alert");
    await userEvent.keyboard(" por titular");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(campo()).toBeValid();
  });

  it("sessão vencida leva ao login", async () => {
    servidor.use(recusar(401, "sessao_necessaria"));
    await abrirCampo();
    await userEvent.keyboard("Ativos{Enter}");
    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("o título que chega com o campo aberto não apaga o texto nem vira nome da pessoa", async () => {
    const pedidos = anotarPedidos();
    let titulo = "Quais tipos de ativo existem";
    const [primeira] = conversasDeExemplo(AGORA);
    const pagina = (): PaginaConversas => ({
      itens: [{ ...primeira!, titulo, titulo_origem: "provisorio" }],
      proximo_cursor: null,
    });
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json(pagina())));
    await abrirCampo(titulo);

    // Outra parte da tela relê a lista, e o título já é o definitivo.
    titulo = "Tipos de ativo";
    servidor.use(recusar(500, "erro_interno"));
    await userEvent.keyboard("Rascunho{Enter}");
    await screen.findByRole("alert");
    expect(campo()).toHaveValue("Rascunho");
    await userEvent.clear(campo());
    await userEvent.keyboard("Quais tipos de ativo existem{Enter}");
    expect(await linkDe("Tipos de ativo")).toBeInTheDocument();
    expect(pedidos).toEqual([{ titulo: "Rascunho" }]);
  });

  it("o que foi renomeado numa busca segue nela até ela mudar, mesmo sem o termo", async () => {
    const nomes = () => screen.getAllByRole("link").map((link) => link.textContent);
    const { rerender } = await abrirCampo("Documentos exigidos para imóvel", "imóvel");
    await userEvent.keyboard("Papéis da casa{Enter}");
    expect(await linkDe("Papéis da casa")).toHaveFocus();
    await pedirNome("Ganho de capital na alienação de imóvel");
    await userEvent.keyboard("Venda da casa{Enter}");
    await linkDe("Venda da casa");
    expect(nomes()).toEqual(["Papéis da casa", "Venda da casa"]);

    const buscar = (filtro: string) => rerender(<ListaConversas aoNavegar={vi.fn()} filtro={filtro} />);
    buscar("dossiê");
    expect(nomes()).toEqual(["Pendências do dossiê CT-001", "Ranking de complexidade dos dossiês"]);
    // A mesma busca, feita de novo, é outra: vale só o que os nomes têm agora.
    buscar("imóvel");
    expect(screen.getByText("Nenhuma conversa com esse título.")).toBeInTheDocument();
    buscar("da casa");
    expect(nomes()).toEqual(["Papéis da casa", "Venda da casa"]);
  });
});
