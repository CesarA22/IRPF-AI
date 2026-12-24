import { screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, ID_COMPARTILHADA, ID_DEMO, TOKEN_COMPARTILHADO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { enderecoPublico } from "@/lib/api/compartilhamento";
import { useConversa, useConversas } from "@/lib/api/conversas";
import type { Conversa } from "@/lib/api/tipos";
import { renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";
import { Compartilhar } from "./compartilhar";

vi.mock("@/lib/api/cliente", async (original) => ({
  ...(await original<typeof import("@/lib/api/cliente")>()),
  irParaLogin: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(irParaLogin).mockClear();
  // A sessão já foi lida quando a conversa está na tela: cada ação é um pedido só.
  definirCsrf(CSRF_MOCK);
});

/** Sem a pausa entre as teclas: com a máquina carregada, ela estoura o tempo do teste. */
const SEM_PAUSA = { delay: null };

const ORIGEM = window.location.origin;
const ENDERECO = new RegExp(`^${ORIGEM}/c/[A-Za-z0-9_-]{43}$`);
const ROTA = "*/v1/conversas/:id/compartilhar";

const erroDaApi = (status: number, code: string) =>
  HttpResponse.json({ error: { code, message: "x", request_id: "req-1" } }, { status });

/** O diálogo na conversa lida da API, como na tela: o link muda quando a conversa em cache muda. */
function NaConversa({ id }: { id: string }) {
  const conversa = useConversa(id);
  return conversa.data ? <Compartilhar conversa={conversa.data} /> : null;
}

/** A lista de conversas, só com o que interessa aqui: quem está compartilhada. */
function Lista() {
  const conversas = useConversas();
  const itens = conversas.data?.pages.flatMap((pagina) => pagina.itens) ?? [];
  return (
    <ul aria-label="Conversas">
      {itens.map((item) => (
        <li key={item.id} data-id={item.id} data-compartilhada={item.compartilhada} />
      ))}
    </ul>
  );
}

/** Os pedidos que o teste fez à API, na ordem: "MÉTODO caminho". */
function pedidos(): string[] {
  const feitos: string[] = [];
  servidor.events.on("request:start", ({ request }) => {
    feitos.push(`${request.method} ${new URL(request.url).pathname.replace(/^\/api/, "")}`);
  });
  return feitos;
}

/** Faz a conversa chegar como o teste precisa, sem mudar o resto do mock. */
function conversaVemComo(muda: (conversa: Conversa) => Conversa) {
  servidor.use(
    http.get("*/v1/conversas/:id", ({ params }) =>
      HttpResponse.json(muda(conversaDeExemplo(String(params.id), AGORA)!)),
    ),
  );
}

async function abrir(usuario: UserEvent): Promise<HTMLElement> {
  await usuario.click(await screen.findByRole("button", { name: "Compartilhar" }));
  return screen.findByRole("dialog", { name: "Compartilhar conversa" });
}

const publico = (token: string) => fetch(`/api/v1/compartilhados/${token}`);
const lida = async (id: string) => (await (await fetch(`/api/v1/conversas/${id}`)).json()) as Conversa;
const campo = () => screen.getByRole<HTMLInputElement>("textbox", { name: "Link público" });
const tokenDoCampo = () => campo().value.slice(`${ORIGEM}/c/`.length);

describe("o endereço do link", () => {
  it("é a origem do app, /c/ e o token: nada da conta nem da conversa", () => {
    expect(enderecoPublico("abc", "https://exemplo.test")).toBe("https://exemplo.test/c/abc");
  });
});

describe("Compartilhar: criar o link", () => {
  it("o diálogo tem nome e descrição, e o foco cai em criar", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);

    expect(dialogo).toHaveAccessibleDescription(/cópia somente leitura, sem entrar no sistema/);
    expect(within(dialogo).getByText(/O link mostra a conversa como ela está agora/)).toBeVisible();
    expect(within(dialogo).getByRole("button", { name: "Criar link" })).toHaveFocus();
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
  });

  it("cria, mostra o endereço, avisa e leva o foco a copiar; o link abre a página pública", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    expect(await within(dialogo).findByRole("textbox", { name: "Link público" })).toHaveAttribute("readonly");
    expect(campo().value).toMatch(ENDERECO);
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");
    expect(within(dialogo).getByRole("button", { name: "Copiar link" })).toHaveFocus();
    expect(within(dialogo).getByText(/^Criado em 22 de dezembro de 2026/)).toBeVisible();
    expect(within(dialogo).queryByRole("button", { name: "Criar link" })).not.toBeInTheDocument();

    // O que está na tela é o link de verdade: o da conversa, e ele abre.
    expect((await lida(ID_DEMO)).compartilhamento?.token).toBe(tokenDoCampo());
    expect((await publico(tokenDoCampo())).status).toBe(200);
  });

  it("enquanto cria, o botão diz que está criando e um segundo clique não pede outro link", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    let soltar = () => {};
    const espera = new Promise<void>((resolve) => (soltar = resolve));
    // Segura a resposta e deixa o mock responder: o link criado é o que a conversa passa a ter.
    servidor.use(
      http.post(ROTA, async () => {
        await espera;
      }),
    );
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    const criando = await within(dialogo).findByRole("button", { name: "Criando link…" });
    expect(criando).toHaveAttribute("aria-busy", "true");
    // Nada de link na tela antes de a API responder.
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    await usuario.click(criando);
    soltar();

    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(campo().value).toMatch(ENDERECO);
    expect(feitos.filter((pedido) => pedido.startsWith("POST "))).toHaveLength(1);
  });

  it.each([
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel")],
    ["a rede cai", () => HttpResponse.error()],
    ["o token vem fora do formato", () => HttpResponse.json({ token: "../login", criado_em: "2026-12-22" })],
    [
      "a data vem fora do formato",
      () => HttpResponse.json({ token: TOKEN_COMPARTILHADO, criado_em: "ontem" }),
    ],
    ["a resposta vem vazia", () => new HttpResponse(null, { status: 204 })],
  ])("quando %s, avisa, não mostra link nenhum e deixa tentar de novo", async (_caso, falha) => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.post(ROTA, falha, { once: true }));
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    expect(await within(dialogo).findByRole("alert")).toHaveTextContent(
      "Não foi possível criar o link. Tente de novo.",
    );
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect(irParaLogin).not.toHaveBeenCalled();

    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    expect(await within(dialogo).findByRole("textbox", { name: "Link público" })).toBeVisible();
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("com a sessão expirada, vai ao login sem mostrar erro nem link", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.post(ROTA, () => erroDaApi(401, "sessao_necessaria")));
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("sem resposta na conversa, não há o que compartilhar: o botão fica desligado e diz por quê", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    conversaVemComo((conversa) => ({
      ...conversa,
      mensagens: conversa.mensagens.filter((mensagem) => mensagem.papel === "user"),
    }));
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);

    const criar = within(dialogo).getByRole("button", { name: "Criar link" });
    expect(criar).toBeDisabled();
    expect(
      within(dialogo).getByText("Esta conversa ainda não tem resposta para compartilhar."),
    ).toBeVisible();
    // O foco fica dentro do diálogo, no que dá para usar.
    expect(dialogo).toContainElement(document.activeElement as HTMLElement);
    await usuario.click(criar);
    expect(feitos.filter((pedido) => pedido.startsWith("POST "))).toHaveLength(0);
  });

  it("a lista passa a dizer que a conversa está compartilhada, sem ser lida de novo", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(
      <>
        <Lista />
        <NaConversa id={ID_DEMO} />
      </>,
    );
    const naLista = () => document.querySelector(`li[data-id="${ID_DEMO}"]`);
    await waitFor(() => expect(naLista()).toHaveAttribute("data-compartilhada", "false"));
    const feitos = pedidos();
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(naLista()).toHaveAttribute("data-compartilhada", "true");
    expect(feitos).not.toContain("GET /v1/conversas");
  });
});

describe("Compartilhar: copiar o link", () => {
  it("com link, abre no endereço com o foco em copiar; copiar confirma na tela e volta depois", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    const endereco = `${ORIGEM}/c/${TOKEN_COMPARTILHADO}`;

    expect(campo()).toHaveValue(endereco);
    const copiar = within(dialogo).getByRole("button", { name: "Copiar link" });
    expect(copiar).toHaveFocus();
    await usuario.click(copiar);

    expect(await within(dialogo).findByRole("button", { name: "Copiado" })).toHaveFocus();
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link copiado.");
    expect(await window.navigator.clipboard.readText()).toBe(endereco);

    await waitFor(() => expect(within(dialogo).getByRole("button", { name: "Copiar link" })).toHaveFocus(), {
      timeout: 3000,
    });
  });

  it("sem permissão para copiar, seleciona o link e diz como copiar pelo teclado", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    vi.spyOn(window.navigator.clipboard, "writeText").mockRejectedValue(new Error("negado"));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));

    expect(
      await within(dialogo).findByText(/Não foi possível copiar\. O link está selecionado/),
    ).toBeVisible();
    expect(campo()).toHaveFocus();
    expect([campo().selectionStart, campo().selectionEnd]).toEqual([0, campo().value.length]);
    expect(within(dialogo).queryByRole("button", { name: "Copiado" })).not.toBeInTheDocument();
  });

  it("o campo do link seleciona tudo ao receber o foco", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    await abrir(usuario);
    await usuario.click(campo());

    expect([campo().selectionStart, campo().selectionEnd]).toEqual([0, campo().value.length]);
  });

  it("se a conversa mudou depois do link, avisa que ele mostra a versão de antes", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    conversaVemComo((conversa) => ({
      ...conversa,
      compartilhamento: { token: TOKEN_COMPARTILHADO, criado_em: "2026-12-20T12:00:00.000Z" },
      atualizada_em: "2026-12-21T12:00:00.000Z",
    }));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);

    expect(within(dialogo).getByText(/^Criado em 20 de dezembro de 2026/)).toHaveTextContent(
      "A conversa mudou depois disso, e o link continua mostrando a versão daquele momento. Para compartilhar a atual, revogue este link e crie outro.",
    );
  });

  it("sem mudança depois do link, não fala em versão antiga", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);

    expect(within(dialogo).queryByText(/A conversa mudou depois/)).not.toBeInTheDocument();
  });
});

describe("Compartilhar: revogar o link", () => {
  it("pede confirmação antes; voltar não revoga e devolve o foco", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));

    const pergunta = within(dialogo).getByRole("group", { name: "Revogar o link?" });
    expect(
      within(pergunta).getByText(/deixa de ver a conversa na hora\. Não dá para desfazer/),
    ).toBeVisible();
    expect(within(pergunta).getByRole("button", { name: "Voltar" })).toHaveFocus();
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();

    await usuario.click(within(pergunta).getByRole("button", { name: "Voltar" }));
    expect(campo()).toHaveValue(`${ORIGEM}/c/${TOKEN_COMPARTILHADO}`);
    expect(within(dialogo).getByRole("button", { name: "Revogar link" })).toHaveFocus();
    expect(feitos.filter((pedido) => pedido.startsWith("DELETE "))).toHaveLength(0);
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(200);
  });

  it("confirmar revoga na hora: a página pública passa a 404 e o diálogo volta a criar", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(200);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));

    expect(await within(dialogo).findByRole("button", { name: "Criar link" })).toHaveFocus();
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link revogado. Ele não abre mais.");
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(404);
    expect((await lida(ID_COMPARTILHADA)).compartilhamento).toBeNull();
  });

  it("um link novo depois de revogar tem outro endereço, e o antigo continua fechado", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await usuario.click(await within(dialogo).findByRole("button", { name: "Criar link" }));

    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(campo().value).toMatch(ENDERECO);
    expect(tokenDoCampo()).not.toBe(TOKEN_COMPARTILHADO);
    expect((await publico(tokenDoCampo())).status).toBe(200);
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(404);
  });

  it("enquanto revoga, o link não some da tela nem o aviso aparece, e um segundo clique não repete", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    servidor.use(
      http.delete(
        ROTA,
        async () => {
          await delay(150);
        },
        { once: true },
      ),
    );
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));

    const revogando = await within(dialogo).findByRole("button", { name: "Revogando…" });
    expect(revogando).toHaveAttribute("aria-busy", "true");
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect(within(dialogo).queryByRole("button", { name: "Criar link" })).not.toBeInTheDocument();
    await usuario.click(revogando);

    expect(await within(dialogo).findByRole("button", { name: "Criar link" })).toBeVisible();
    expect(feitos.filter((pedido) => pedido.startsWith("DELETE "))).toHaveLength(1);
  });

  it.each([
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel")],
    ["a rede cai", () => HttpResponse.error()],
  ])("quando %s, não diz que revogou: avisa que o link pode continuar no ar", async (_caso, falha) => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.delete(ROTA, falha, { once: true }));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));

    expect(await within(dialogo).findByRole("alert")).toHaveTextContent(
      "Não foi possível revogar. O link pode continuar no ar. Tente de novo.",
    );
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect(within(dialogo).getByRole("group", { name: "Revogar o link?" })).toBeVisible();
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(200);
    expect(irParaLogin).not.toHaveBeenCalled();

    // De novo, agora com a API de pé.
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    expect(await within(dialogo).findByRole("button", { name: "Criar link" })).toBeVisible();
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(404);
  });

  it("com a sessão expirada, vai ao login e não diz que revogou", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.delete(ROTA, () => erroDaApi(401, "sessao_necessaria")));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));

    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
  });
});

describe("Compartilhar: abrir e fechar", () => {
  it("Esc fecha e devolve o foco ao botão que abriu", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    await abrir(usuario);
    await usuario.keyboard("{Escape}");

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Compartilhar" })).toHaveFocus();
  });

  it("o botão de fechar vem depois das ações, e o foco não sai do diálogo", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);

    const ordem = ["Fechar", "Link público", "Revogar link", "Copiar link"];
    for (const nome of ordem) {
      await usuario.tab();
      expect(document.activeElement).toHaveAccessibleName(nome);
      expect(dialogo).toContainElement(document.activeElement as HTMLElement);
    }
    await usuario.click(within(dialogo).getByRole("button", { name: "Fechar" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("cada abertura começa do começo: sem a confirmação nem o aviso da vez anterior", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    let dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));
    await within(dialogo).findByRole("button", { name: "Copiado" });
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    expect(within(dialogo).getByRole("group", { name: "Revogar o link?" })).toBeVisible();
    await usuario.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    dialogo = await abrir(usuario);
    expect(within(dialogo).queryByRole("group", { name: "Revogar o link?" })).not.toBeInTheDocument();
    expect(campo()).toHaveValue(`${ORIGEM}/c/${TOKEN_COMPARTILHADO}`);
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect(within(dialogo).getByRole("button", { name: "Copiar link" })).toHaveFocus();
  });

  it("o erro de uma tentativa não volta na abertura seguinte", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.post(ROTA, () => erroDaApi(502, "api_indisponivel"), { once: true }));
    renderizar(<NaConversa id={ID_DEMO} />);
    let dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await within(dialogo).findByRole("alert");
    await usuario.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    dialogo = await abrir(usuario);
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
  });
});
