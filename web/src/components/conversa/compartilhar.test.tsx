import { onlineManager } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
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

const mutacoes = (feitos: string[]) => feitos.filter((pedido) => /^(POST|DELETE) /.test(pedido));

/**
 * Segura os pedidos de um método ANTES de eles chegarem ao mock, até o teste soltar: é o pedido
 * lento no caminho. Solto, ele segue para o mock, ou recebe a resposta que o teste der.
 */
function segurar(metodo: "post" | "delete", resposta?: () => Response) {
  let soltar = () => {};
  const solto = new Promise<void>((resolve) => (soltar = resolve));
  const barreira = { soltar, chegaram: 0 };
  servidor.use(
    http[metodo](ROTA, async () => {
      barreira.chegaram += 1;
      await solto;
      return resposta?.();
    }),
  );
  return barreira;
}

/** A API faz o que foi pedido, e a resposta se perde no caminho de volta. */
function perderAResposta(metodo: "post" | "delete") {
  servidor.use(
    http[metodo](
      ROTA,
      async ({ request }) => {
        // O "content-length" é de cada pedido. Copiado, há versão do Node que recusa o pedido refeito.
        const cabecalhos = new Headers(request.headers);
        cabecalhos.delete("content-length");
        await fetch(request.url, { method: request.method, headers: cabecalhos });
        return HttpResponse.error();
      },
      { once: true },
    ),
  );
}

/** Os tokens de todo link que a API criou durante o teste, mesmo os que não chegaram à tela. */
function linksCriados(): string[] {
  const tokens: string[] = [];
  servidor.events.on("response:mocked", async ({ request, response }) => {
    if (request.method !== "POST" || !response.ok) return;
    const corpo = (await response.clone().json()) as { token?: string };
    if (corpo.token) tokens.push(corpo.token);
  });
  return tokens;
}

/** Faz a conversa chegar como o teste precisa, sem mudar o resto do mock. */
function conversaVemComo(muda: (conversa: Conversa) => Conversa) {
  servidor.use(
    http.get("*/v1/conversas/:id", ({ params }) =>
      HttpResponse.json(muda(conversaDeExemplo(String(params.id), AGORA)!)),
    ),
  );
}

/** Em outra aba, o link foi revogado e outro foi criado. De volta a esta, a conversa é lida de novo. */
function trocarEmOutraAba(): string {
  const outro = TOKEN_COMPARTILHADO.split("").reverse().join("");
  conversaVemComo((conversa) => ({
    ...conversa,
    compartilhamento: { token: outro, criado_em: AGORA.toISOString() },
  }));
  fireEvent(window, new Event("visibilitychange"));
  return outro;
}

async function abrir(usuario: UserEvent): Promise<HTMLElement> {
  await usuario.click(await screen.findByRole("button", { name: "Compartilhar" }));
  return screen.findByRole("dialog", { name: "Compartilhar conversa" });
}

async function fechar(usuario: UserEvent): Promise<void> {
  await usuario.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

/** Do endereço na tela à revogação confirmada. */
async function revogar(usuario: UserEvent, dialogo: HTMLElement): Promise<void> {
  await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
  await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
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
    const criacao = segurar("post");
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    const criando = await within(dialogo).findByRole("button", { name: "Criando link…" });
    expect(criando).toHaveAttribute("aria-busy", "true");
    // Nada de link na tela antes de a API responder.
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    await usuario.click(criando);
    criacao.soltar();

    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(campo().value).toMatch(ENDERECO);
    expect(feitos.filter((pedido) => pedido.startsWith("POST "))).toHaveLength(1);
  });

  it.each([
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel")],
    ["a rede cai", () => HttpResponse.error()],
    ["o token vem fora do formato", () => HttpResponse.json({ token: "../login", criado_em: "2026-12-22" })],
    [
      "o token vem com um caractere a mais",
      () => HttpResponse.json({ token: `${TOKEN_COMPARTILHADO}A`, criado_em: "2026-12-22" }),
    ],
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
    /** Quem está compartilhada, pela lista: o id de cada conversa e o que ela diz. */
    const naLista = () =>
      Object.fromEntries(
        [...document.querySelectorAll("li")].map((item) => [item.dataset.id, item.dataset.compartilhada]),
      );
    await waitFor(() => expect(naLista()).toHaveProperty(ID_DEMO, "false"));
    const antes = naLista();
    const feitos = pedidos();
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    await within(dialogo).findByRole("textbox", { name: "Link público" });
    // Só ela muda: as outras continuam como estavam.
    expect(naLista()).toEqual({ ...antes, [ID_DEMO]: "true" });
    expect(Object.values(antes)).toContain("false");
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

  it("copiar de novo antes de a confirmação sair conta o tempo do começo", async () => {
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(userEvent.setup(SEM_PAUSA));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const usuario = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));
    const copiado = await within(dialogo).findByRole("button", { name: "Copiado" });
    await act(() => vi.advanceTimersByTimeAsync(1500));
    await usuario.click(copiado);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(within(dialogo).getByRole("button", { name: "Copiado" })).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(within(dialogo).getByRole("button", { name: "Copiar link" })).toBeVisible();
  });

  it("a confirmação é do endereço copiado: o link criado em seguida começa em Copiar link", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    const antigo = campo().value;
    const comecou = Date.now();
    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));
    await within(dialogo).findByRole("button", { name: "Copiado" });

    await revogar(usuario, dialogo);
    await usuario.click(await within(dialogo).findByRole("button", { name: "Criar link" }));
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    // Antes de vencer o tempo da primeira confirmação, que é quando o erro aparecia.
    expect(Date.now() - comecou).toBeLessThan(2000);
    expect(campo().value).not.toBe(antigo);
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");
    expect(within(dialogo).queryByRole("button", { name: "Copiado" })).not.toBeInTheDocument();
    expect(await window.navigator.clipboard.readText()).toBe(antigo);

    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));
    expect(await within(dialogo).findByRole("button", { name: "Copiado" })).toBeVisible();
    expect(await window.navigator.clipboard.readText()).toBe(campo().value);
  });

  it("a confirmação também não passa para o link que veio de outra aba", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));
    await within(dialogo).findByRole("button", { name: "Copiado" });

    const outro = trocarEmOutraAba();
    await waitFor(() => expect(campo()).toHaveValue(`${ORIGEM}/c/${outro}`));
    expect(within(dialogo).getByRole("button", { name: "Copiar link" })).toBeVisible();
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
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
    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));
    await within(dialogo).findByRole("button", { name: "Copiado" });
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
    // O que foi dito antes da pergunta (a cópia) ficou para trás.
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect(within(dialogo).getByRole("button", { name: "Copiar link" })).toBeVisible();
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

    expect(await within(dialogo).findByRole("button", { name: "Criar link" })).toBeVisible();
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link revogado. Ele não abre mais.");
    // O foco não vai para "Criar link": um Enter a mais criaria outro link público.
    expect(dialogo).toHaveFocus();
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
    const revogacao = segurar("delete");
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));

    const revogando = await within(dialogo).findByRole("button", { name: "Revogando…" });
    expect(revogando).toHaveAttribute("aria-busy", "true");
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect(within(dialogo).queryByRole("button", { name: "Criar link" })).not.toBeInTheDocument();
    // Voltar não desfaz o que já foi pedido: fica desligado até a resposta.
    expect(within(dialogo).getByRole("button", { name: "Voltar" })).toBeDisabled();
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(200);
    await usuario.click(revogando);
    revogacao.soltar();

    expect(await within(dialogo).findByRole("button", { name: "Criar link" })).toBeVisible();
    expect(feitos.filter((pedido) => pedido.startsWith("DELETE "))).toHaveLength(1);
  });

  it.each([
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel")],
    ["a rede cai", () => HttpResponse.error()],
    // O pedido foi aceito, e não cumprido: o link continua abrindo.
    ["a API responde 202", () => HttpResponse.json({ status: "aceito" }, { status: 202 })],
    ["a API responde 200 com o link", () => HttpResponse.json({ token: TOKEN_COMPARTILHADO })],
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

describe("Compartilhar: uma operação de cada vez", () => {
  const CANCELADA = "Criação cancelada. Nenhum link ficou no ar.";
  const REVOGADO = "Link revogado. Ele não abre mais.";

  it("fechar durante a criação a cancela: o link que nascer depois é revogado", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    const criados = linksCriados();
    const criacao = segurar("post");
    renderizar(<NaConversa id={ID_DEMO} />);
    let dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await waitFor(() => expect(criacao.chegaram).toBe(1));
    await fechar(usuario);

    // Reaberto com o pedido ainda no caminho: é ele que está na tela, e nenhum outro começa.
    dialogo = await abrir(usuario);
    const cancelando = within(dialogo).getByRole("button", { name: "Cancelando…" });
    expect(cancelando).toHaveAttribute("aria-busy", "true");
    expect(cancelando).toHaveFocus();
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    await usuario.click(cancelando);
    await usuario.keyboard("{Enter}");
    criacao.soltar();

    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(CANCELADA));
    expect(within(dialogo).getByRole("button", { name: "Criar link" })).toHaveFocus();
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect(mutacoes(feitos)).toEqual([
      `POST /v1/conversas/${ID_DEMO}/compartilhar`,
      `DELETE /v1/conversas/${ID_DEMO}/compartilhar`,
    ]);
    // O link que nasceu do pedido lento não abre, e a conversa não tem nenhum.
    expect(criados).toHaveLength(1);
    expect((await publico(criados[0]!)).status).toBe(404);
    expect((await lida(ID_DEMO)).compartilhamento).toBeNull();

    // Terminada a operação, dá para criar de novo, e este link fica.
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect((await publico(tokenDoCampo())).status).toBe(200);
  });

  it("fechar durante a revogação não a cancela, e nada começa antes de ela terminar", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    const revogacao = segurar("delete");
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    let dialogo = await abrir(usuario);
    await revogar(usuario, dialogo);
    await waitFor(() => expect(revogacao.chegaram).toBe(1));
    await fechar(usuario);

    dialogo = await abrir(usuario);
    const revogando = within(dialogo).getByRole("button", { name: "Revogando…" });
    expect(revogando).toHaveFocus();
    expect(within(dialogo).getByRole("button", { name: "Voltar" })).toBeDisabled();
    expect(within(dialogo).queryByRole("button", { name: "Criar link" })).not.toBeInTheDocument();
    await usuario.click(revogando);
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(200);
    revogacao.soltar();

    // O foco e o aviso são os do desfecho, mesmo com o diálogo aberto depois do pedido.
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect(dialogo).toHaveFocus();
    expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(404);

    // O link criado depois não é derrubado pela revogação de antes.
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect((await publico(tokenDoCampo())).status).toBe(200);
    expect(mutacoes(feitos).map((pedido) => pedido.split(" ")[0])).toEqual(["DELETE", "POST"]);
  });

  it("fechado o diálogo, a operação termina sozinha, e a abertura seguinte conta o desfecho", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const revogacao = segurar("delete");
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    await revogar(usuario, await abrir(usuario));
    await waitFor(() => expect(revogacao.chegaram).toBe(1));
    await fechar(usuario);
    revogacao.soltar();
    await waitFor(async () => expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(404));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    const dialogo = await abrir(usuario);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect(within(dialogo).getByRole("button", { name: "Criar link" })).toHaveFocus();
    // Visto uma vez, o aviso não volta.
    await fechar(usuario);
    expect(within(await abrir(usuario)).getByRole("status")).toBeEmptyDOMElement();
  });

  it("sair da conversa com o diálogo aberto também cancela, e a volta não solta outra operação", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    const criacao = segurar("post");
    const tela = renderizar(<NaConversa key="a" id={ID_DEMO} />);
    await usuario.click(within(await abrir(usuario)).getByRole("button", { name: "Criar link" }));
    await waitFor(() => expect(criacao.chegaram).toBe(1));

    // Outra conversa não espera por esta: a operação é de cada uma.
    tela.rerender(<NaConversa key="b" id={ID_COMPARTILHADA} />);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const daOutra = await abrir(usuario);
    await revogar(usuario, daOutra);
    await waitFor(() => expect(within(daOutra).getByRole("status")).toHaveTextContent(REVOGADO));

    tela.rerender(<NaConversa key="c" id={ID_DEMO} />);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Cancelando…" }));
    criacao.soltar();
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(CANCELADA));
    expect(mutacoes(feitos)).toEqual([
      `POST /v1/conversas/${ID_DEMO}/compartilhar`,
      `DELETE /v1/conversas/${ID_COMPARTILHADA}/compartilhar`,
      `DELETE /v1/conversas/${ID_DEMO}/compartilhar`,
    ]);
    expect((await lida(ID_DEMO)).compartilhamento).toBeNull();
  });

  it("a revogação que falha com o diálogo fechado avisa ao lado do botão, até ser vista", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const revogacao = segurar("delete", () => erroDaApi(502, "api_indisponivel"));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    await revogar(usuario, await abrir(usuario));
    await waitFor(() => expect(revogacao.chegaram).toBe(1));
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    revogacao.soltar();
    expect(await screen.findByRole("alert")).toHaveTextContent("O link pode estar no ar");

    const dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("alert")).toHaveTextContent(
      "Não foi possível revogar. O link pode continuar no ar. Tente de novo.",
    );
    // O aviso curto é só de quem está fora: não fica atrás do diálogo.
    expect(screen.queryByText("O link pode estar no ar")).not.toBeInTheDocument();
    expect(campo()).toHaveValue(`${ORIGEM}/c/${TOKEN_COMPARTILHADO}`);
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(within(await abrir(usuario)).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a revogação que falha depois de a pessoa sair da conversa avisa quando ela volta", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const revogacao = segurar("delete", () => erroDaApi(502, "api_indisponivel"));
    const tela = renderizar(<NaConversa key="a" id={ID_COMPARTILHADA} />);
    await revogar(usuario, await abrir(usuario));
    await waitFor(() => expect(revogacao.chegaram).toBe(1));

    const respondida = new Promise((resolve) => servidor.events.on("response:mocked", resolve));
    tela.rerender(<p>Outra tela</p>);
    revogacao.soltar();
    await respondida;
    // Ninguém acompanha o pedido enquanto ele falha: o desfecho tem de esperar guardado.
    await act(() => delay(50));

    tela.rerender(<NaConversa key="b" id={ID_COMPARTILHADA} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("O link pode estar no ar");
    expect(within(await abrir(usuario)).getByRole("alert")).toHaveTextContent(
      "Não foi possível revogar. O link pode continuar no ar. Tente de novo.",
    );
  });

  it("pedir de novo para revogar começa sem o erro da vez anterior", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.delete(ROTA, () => erroDaApi(502, "api_indisponivel"), { once: true }));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await revogar(usuario, dialogo);
    await within(dialogo).findByRole("alert");
    await usuario.click(within(dialogo).getByRole("button", { name: "Voltar" }));

    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    expect(within(dialogo).getByRole("group", { name: "Revogar o link?" })).toBeVisible();
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("o cancelamento que falha deixa o link à vista, para ser revogado", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const criacao = segurar("post");
    servidor.use(http.delete(ROTA, () => erroDaApi(502, "api_indisponivel"), { once: true }));
    renderizar(<NaConversa id={ID_DEMO} />);
    await usuario.click(within(await abrir(usuario)).getByRole("button", { name: "Criar link" }));
    await waitFor(() => expect(criacao.chegaram).toBe(1));
    await fechar(usuario);
    criacao.soltar();
    expect(await screen.findByRole("alert")).toHaveTextContent("O link pode estar no ar");

    const dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("alert")).toHaveTextContent(
      "Não foi possível cancelar a criação. O link pode estar no ar.",
    );
    const token = tokenDoCampo();
    expect((await publico(token)).status).toBe(200);
    await revogar(usuario, dialogo);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect((await publico(token)).status).toBe(404);
  });

  it("cancelar uma criação que falhou também confere com a API que não há link", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    const criacao = segurar("post", () => erroDaApi(502, "api_indisponivel"));
    renderizar(<NaConversa id={ID_DEMO} />);
    await usuario.click(within(await abrir(usuario)).getByRole("button", { name: "Criar link" }));
    await waitFor(() => expect(criacao.chegaram).toBe(1));
    await fechar(usuario);
    criacao.soltar();
    await waitFor(() => expect(mutacoes(feitos)).toHaveLength(2));

    const dialogo = await abrir(usuario);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(CANCELADA));
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a tela segue a resposta de cada ação, mesmo que a releitura da conversa falhe", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    servidor.use(http.get("*/v1/conversas/:id", () => erroDaApi(502, "api_indisponivel")));
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");
    const token = tokenDoCampo();
    expect((await publico(token)).status).toBe(200);

    await revogar(usuario, dialogo);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect((await publico(token)).status).toBe(404);
  });

  it("se a API criou o link e a resposta se perdeu, o link aparece", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    perderAResposta("post");
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
    expect((await publico(tokenDoCampo())).status).toBe(200);
  });

  it("se a API revogou o link e a resposta se perdeu, o diálogo diz que revogou", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    perderAResposta("delete");
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await revogar(usuario, dialogo);

    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("sem rede, falha na hora, e o pedido não sai sozinho quando a rede volta", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    servidor.use(http.post(ROTA, () => HttpResponse.error(), { once: true }));
    onlineManager.setOnline(false);
    try {
      await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
      expect(await within(dialogo).findByRole("alert")).toHaveTextContent(
        "Não foi possível criar o link. Tente de novo.",
      );
    } finally {
      onlineManager.setOnline(true);
    }
    const feitos = pedidos();
    await waitFor(() => expect(feitos).toContain(`GET /v1/conversas/${ID_DEMO}`));
    expect(mutacoes(feitos)).toEqual([]);
    expect((await lida(ID_DEMO)).compartilhamento).toBeNull();
  });

  it("o segundo clique de um clique duplo em revogar não cria outro link", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await revogar(usuario, dialogo);
    const criar = await within(dialogo).findByRole("button", { name: "Criar link" });

    fireEvent.click(criar, { detail: 2 });
    // Tempo de sobra para o pedido sair e a resposta chegar, se o clique valesse.
    await act(() => delay(100));
    expect(within(dialogo).getByRole("button", { name: "Criar link" })).toBeVisible();
    expect(mutacoes(feitos)).toHaveLength(1);
    fireEvent.click(criar, { detail: 1 });
    await within(dialogo).findByRole("textbox", { name: "Link público" });
  });

  it("sem revogação antes, um clique rápido em criar vale mesmo sendo o segundo", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    fireEvent.click(within(dialogo).getByRole("button", { name: "Criar link" }), { detail: 2 });
    await within(dialogo).findByRole("textbox", { name: "Link público" });
  });

  it("a confirmação de revogar é do link que estava na tela: com outro no lugar, ela se desfaz", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    expect(within(dialogo).getByRole("group", { name: "Revogar o link?" })).toBeVisible();

    const outro = trocarEmOutraAba();
    await waitFor(() => expect(campo()).toHaveValue(`${ORIGEM}/c/${outro}`));
    expect(within(dialogo).queryByRole("group", { name: "Revogar o link?" })).not.toBeInTheDocument();
    expect(mutacoes(feitos)).toEqual([]);
  });

  it("ao abrir, confere com a API se o link ainda existe", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    await screen.findByRole("button", { name: "Compartilhar" });
    // Revogado em outra aba.
    conversaVemComo((conversa) => ({ ...conversa, compartilhada: false, compartilhamento: null }));
    const dialogo = await abrir(usuario);

    expect(await within(dialogo).findByRole("button", { name: "Criar link" })).toBeVisible();
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    // Quem ia copiar com Enter não cria um link sem querer.
    expect(dialogo).toHaveFocus();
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

  it("quem foi para o botão de fechar enquanto esperava fica nele quando o passo muda", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const criacao = segurar("post");
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await usuario.tab();
    const fecharDoDialogo = within(dialogo).getByRole("button", { name: "Fechar" });
    expect(fecharDoDialogo).toHaveFocus();

    criacao.soltar();
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(fecharDoDialogo).toHaveFocus();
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
