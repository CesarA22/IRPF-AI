import { MutationCache, notifyManager, onlineManager, type QueryClient } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, ID_COMPARTILHADA, ID_DEMO, TOKEN_COMPARTILHADO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { enderecoPublico, useLinkPublico } from "@/lib/api/compartilhamento";
import { chaves, useConversa, useConversas } from "@/lib/api/conversas";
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

/** A API recusou: não há link. */
const FALHOU_AO_CRIAR = "Não foi possível criar o link. Tente de novo.";
/** Sem resposta que garanta: o link pode ter sido gravado, ou ainda ser. */
const SEM_CONFIRMACAO =
  "Não foi possível confirmar a criação. O link pode estar no ar: se ele não aparecer aqui, tente de novo.";
const CANCELADA = "Criação cancelada. Nenhum link ficou no ar.";
const CANCELAMENTO_SEM_CONFIRMACAO =
  "Não foi possível confirmar o cancelamento. O link pode estar no ar: se ele aparecer aqui, revogue.";
const REVOGADO = "Link revogado. Ele não abre mais.";
const REVOGADO_COM_DUVIDA =
  "Link revogado, mas uma criação anterior ficou sem resposta. Outro link pode estar no ar: se ele aparecer aqui, revogue.";
const REVOGACAO_FALHOU = "Não foi possível revogar. O link pode continuar no ar. Tente de novo.";
const CANCELAMENTO_FALHOU = "Não foi possível cancelar a criação. O link pode estar no ar.";
const OUTRO_LINK =
  "Há outro link no ar. Ele veio de outra aba ou de uma criação que tinha ficado sem resposta.";
const SAIU_DO_AR = "O link criado saiu do ar. Se ainda precisar dele, crie outro.";
/** O aviso ao lado do botão, com o diálogo fechado. */
const FORA_DO_DIALOGO = "O link pode estar no ar";

const erroDaApi = (status: number, code: string) =>
  HttpResponse.json({ error: { code, message: "x", request_id: "req-1" } }, { status });

/** O diálogo na conversa lida da API, como na tela: o link muda quando a conversa em cache muda. */
function NaConversa({ id }: { id: string }) {
  const conversa = useConversa(id);
  return conversa.data ? <Compartilhar conversa={conversa.data} /> : null;
}

/** As ações do diálogo sem ele. No jsdom ele some assim que fecha, e nada alcança o que está saindo. */
function Acoes({ conversa }: { conversa: Conversa }) {
  const { abrir, fechar, criar, revogar } = useLinkPublico(conversa);
  return Object.entries({ abrir, fechar, criar, revogar }).map(([nome, acao]) => (
    <button key={nome} onClick={acao}>
      {nome}
    </button>
  ));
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
function segurar(metodo: "post" | "delete", resposta?: () => Response, opcoes?: { once: boolean }) {
  let soltar = () => {};
  const solto = new Promise<void>((resolve) => (soltar = resolve));
  const barreira = { soltar, chegaram: 0 };
  servidor.use(
    http[metodo](
      ROTA,
      async () => {
        barreira.chegaram += 1;
        await solto;
        return resposta?.();
      },
      opcoes,
    ),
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

/**
 * A criação que chega à API e perde a resposta: o navegador recebe a falha quando o teste mandar, e o
 * link só é gravado depois, também quando o teste mandar. As criações seguintes vão direto ao mock.
 */
function perderACriacao(falha: () => Response = () => erroDaApi(502, "api_indisponivel")) {
  const barreira = segurar("post", falha, { once: true });
  return { chegou: () => waitFor(() => expect(barreira.chegaram).toBe(1)), falhar: barreira.soltar };
}

/** A API grava a criação que tinha perdido a resposta. Quem pediu não fica sabendo. */
async function gravarAtrasada(id: string): Promise<string> {
  const resposta = await fetch(`/api/v1/conversas/${id}/compartilhar`, {
    method: "POST",
    headers: { "X-CSRF-Token": CSRF_MOCK },
  });
  return ((await resposta.json()) as { token: string }).token;
}

/** O mesmo com a revogação: a API a grava depois de quem pediu ter recebido a falha. */
const revogarAtrasada = (id: string) =>
  fetch(`/api/v1/conversas/${id}/compartilhar`, {
    method: "DELETE",
    headers: { "X-CSRF-Token": CSRF_MOCK },
  });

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

/** Em outra aba, o link foi revogado e outro foi criado. A releitura no fim de uma resposta o traz. */
async function trocarEmOutraAba(queryClient: QueryClient): Promise<string> {
  const outro = TOKEN_COMPARTILHADO.split("").reverse().join("");
  conversaVemComo((conversa) => ({
    ...conversa,
    compartilhamento: { token: outro, criado_em: AGORA.toISOString() },
  }));
  await act(() => queryClient.invalidateQueries({ queryKey: chaves.conversa(ID_COMPARTILHADA) }));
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
    ["a API recusa", () => erroDaApi(409, "conflito"), FALHOU_AO_CRIAR],
    ["a API pede para esperar", () => erroDaApi(429, "muitas_tentativas"), FALHOU_AO_CRIAR],
    ["a API responde 500", () => erroDaApi(500, "erro_interno"), SEM_CONFIRMACAO],
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel"), SEM_CONFIRMACAO],
    ["a rede cai", () => HttpResponse.error(), SEM_CONFIRMACAO],
    [
      "o token vem fora do formato",
      () => HttpResponse.json({ token: "../login", criado_em: "2026-12-22" }),
      SEM_CONFIRMACAO,
    ],
    [
      "o token vem com um caractere a mais",
      () => HttpResponse.json({ token: `${TOKEN_COMPARTILHADO}A`, criado_em: "2026-12-22" }),
      SEM_CONFIRMACAO,
    ],
    [
      "a data vem fora do formato",
      () => HttpResponse.json({ token: TOKEN_COMPARTILHADO, criado_em: "ontem" }),
      SEM_CONFIRMACAO,
    ],
    ["a resposta vem vazia", () => new HttpResponse(null, { status: 204 }), SEM_CONFIRMACAO],
  ])("quando %s, avisa, não mostra link nenhum e deixa tentar de novo", async (_caso, falha, aviso) => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.post(ROTA, falha, { once: true }));
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

    expect((await within(dialogo).findByRole("alert")).textContent).toBe(aviso);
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
    // O prazo de cada cópia já está contando quando o relógio anda, mesmo com a máquina ocupada.
    const clicar = (botao: HTMLElement) => act(() => usuario.click(botao));
    await clicar(within(dialogo).getByRole("button", { name: "Copiar link" }));
    const copiado = await within(dialogo).findByRole("button", { name: "Copiado" });
    await act(() => vi.advanceTimersByTimeAsync(1500));
    await clicar(copiado);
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
    const { queryClient } = renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Copiar link" }));
    await within(dialogo).findByRole("button", { name: "Copiado" });

    const outro = await trocarEmOutraAba(queryClient);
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

    expect(await within(dialogo).findByRole("alert")).toHaveTextContent(REVOGACAO_FALHOU);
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
    expect(within(dialogo).getByRole("alert")).toHaveTextContent(REVOGACAO_FALHOU);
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
    expect(within(await abrir(usuario)).getByRole("alert")).toHaveTextContent(REVOGACAO_FALHOU);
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

  it("cancelar uma criação que a API recusou termina sem dúvida: não há link", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    const criacao = segurar("post", () => erroDaApi(429, "muitas_tentativas"));
    renderizar(<NaConversa id={ID_DEMO} />);
    await usuario.click(within(await abrir(usuario)).getByRole("button", { name: "Criar link" }));
    await waitFor(() => expect(criacao.chegaram).toBe(1));
    await fechar(usuario);
    criacao.soltar();
    await waitFor(() => expect(mutacoes(feitos)).toHaveLength(2));

    const dialogo = await abrir(usuario);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(CANCELADA));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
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
      expect(await within(dialogo).findByRole("alert")).toHaveTextContent(SEM_CONFIRMACAO);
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
    const { queryClient } = renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    expect(within(dialogo).getByRole("group", { name: "Revogar o link?" })).toBeVisible();

    const outro = await trocarEmOutraAba(queryClient);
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

  it("a leitura que já estava a caminho não tira da tela o link que acabou de nascer", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    await screen.findByRole("button", { name: "Compartilhar" });
    const semLink = await lida(ID_DEMO);
    let responder = () => {};
    const respondida = new Promise<void>((resolve) => (responder = resolve));
    servidor.use(
      http.get("*/v1/conversas/:id", () => respondida.then(() => HttpResponse.json(semLink)), { once: true }),
    );
    const dialogo = await abrir(usuario);
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    responder();
    await act(() => delay(50));
    expect(campo()).toBeVisible();
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("o pedido recusado também relê a conversa: ela pode ter mudado em outra aba", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    const outro = await gravarAtrasada(ID_DEMO);
    servidor.use(http.post(ROTA, () => erroDaApi(429, "muitas_tentativas"), { once: true }));
    await usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(tokenDoCampo()).toBe(outro);
  });
});

describe("Compartilhar: o pedido que ficou sem resposta", () => {
  /** Até quando a API ainda pode gravar um pedido que perdeu a resposta. */
  const PRAZO_MS = 120_000;
  const daDemo = (metodo: "POST" | "DELETE") => `${metodo} /v1/conversas/${ID_DEMO}/compartilhar`;

  // O relógio anda sozinho, no passo do real, e o teste o adianta quando precisa.
  beforeEach(() => void vi.useFakeTimers({ shouldAdvanceTime: true }));
  const passar = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  const criar = (usuario: UserEvent, dialogo: HTMLElement) =>
    usuario.click(within(dialogo).getByRole("button", { name: "Criar link" }));

  /** Cria e fecha antes da resposta, que se perde. Termina com a revogação já confirmada pela API. */
  async function cancelarSemResposta(usuario: UserEvent, falha?: () => Response) {
    const feitos = pedidos();
    const criacao = perderACriacao(falha);
    await criar(usuario, await abrir(usuario));
    await criacao.chegou();
    await fechar(usuario);
    criacao.falhar();
    expect(await screen.findByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    expect(mutacoes(feitos)).toEqual([daDemo("POST"), daDemo("DELETE")]);
  }

  it.each([
    ["a API responde 502", () => erroDaApi(502, "api_indisponivel")],
    ["a rede cai", () => HttpResponse.error()],
  ])("cancelada, e %s: avisa fora do diálogo, e o link que nasce depois se revoga", async (_caso, falha) => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    await cancelarSemResposta(usuario, falha);
    // Revogada e relida, a conversa não tem link: a criação ainda não foi gravada.
    await passar(1000);
    expect((await lida(ID_DEMO)).compartilhamento).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);

    const token = await gravarAtrasada(ID_DEMO);
    expect((await publico(token)).status).toBe(200);
    const dialogo = await abrir(usuario);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(tokenDoCampo()).toBe(token);
    expect(within(dialogo).getByRole("alert").textContent).toBe(CANCELAMENTO_FALHOU);
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();

    // O link que apareceu era o da criação perdida: revogado, não resta dúvida.
    await revogar(usuario, dialogo);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect((await publico(token)).status).toBe(404);
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("com o diálogo reaberto antes da falha, nada confirma o cancelamento, e o link aparece sozinho", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    const criacao = perderACriacao();
    renderizar(<NaConversa id={ID_DEMO} />);
    await criar(usuario, await abrir(usuario));
    await criacao.chegou();
    await fechar(usuario);
    const dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("button", { name: "Cancelando…" })).toHaveFocus();
    criacao.falhar();

    expect((await within(dialogo).findByRole("alert")).textContent).toBe(CANCELAMENTO_SEM_CONFIRMACAO);
    expect(mutacoes(feitos)).toEqual([daDemo("POST"), daDemo("DELETE")]);
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();

    const token = await gravarAtrasada(ID_DEMO);
    await passar(5000);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(tokenDoCampo()).toBe(token);
    expect(within(dialogo).getByRole("alert").textContent).toBe(CANCELAMENTO_FALHOU);
    await revogar(usuario, dialogo);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect((await publico(token)).status).toBe(404);
  });

  it("o aviso continua depois de visto, enquanto a API pode gravar, e sai quando não pode mais", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    await cancelarSemResposta(usuario);
    let dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("alert").textContent).toBe(CANCELAMENTO_SEM_CONFIRMACAO);
    await fechar(usuario);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);

    await passar(PRAZO_MS - 20_000);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("alert").textContent).toBe(CANCELAMENTO_SEM_CONFIRMACAO);
    await fechar(usuario);
    await passar(30_000);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());

    // Lida depois do prazo, a conversa não tem link: agora dá para afirmar, uma vez.
    dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("status")).toHaveTextContent(CANCELADA);
    await fechar(usuario);
    expect(within(await abrir(usuario)).getByRole("status")).toBeEmptyDOMElement();
    // E a conversa deixa de ser relida.
    await passar(1000);
    const feitos = pedidos();
    await passar(60_000);
    expect(feitos).toEqual([]);
  });

  it("a leitura que falha não encerra a dúvida, nem depois do prazo", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    await cancelarSemResposta(usuario);
    let fora = true;
    servidor.use(
      http.get("*/v1/conversas/:id", () => (fora ? erroDaApi(502, "api_indisponivel") : undefined)),
    );
    await passar(PRAZO_MS + 30_000);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);

    fora = false;
    await passar(5000);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("sem cancelar, o link que nasce com o diálogo fechado também avisa, até ser visto", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const criacao = perderACriacao();
    renderizar(<NaConversa id={ID_DEMO} />);
    let dialogo = await abrir(usuario);
    await criar(usuario, dialogo);
    criacao.falhar();
    expect((await within(dialogo).findByRole("alert")).textContent).toBe(SEM_CONFIRMACAO);
    await fechar(usuario);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);

    const token = await gravarAtrasada(ID_DEMO);
    // O prazo não encerra este aviso: o link está no ar, e a pessoa ainda não sabe.
    await passar(PRAZO_MS + 10_000);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    dialogo = await abrir(usuario);
    expect(tokenDoCampo()).toBe(token);
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("sem cancelar e sem link até o fim do prazo, a criação falhou: o aviso de fora sai", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const criacao = perderACriacao();
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await criar(usuario, dialogo);
    criacao.falhar();
    await within(dialogo).findByText(SEM_CONFIRMACAO);
    await fechar(usuario);
    await passar(PRAZO_MS + 10_000);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(within(await abrir(usuario)).getByRole("alert").textContent).toBe(FALHOU_AO_CRIAR);
  });

  it("enquanto ela pode ser gravada, nenhum pedido seguinte afirma que não há link", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const perdida = perderACriacao();
    renderizar(<NaConversa id={ID_DEMO} />);
    let dialogo = await abrir(usuario);
    await criar(usuario, dialogo);
    perdida.falhar();
    await within(dialogo).findByText(SEM_CONFIRMACAO);

    // A segunda criação dá certo e é revogada. Só o link dela está fora do ar com certeza.
    await criar(usuario, dialogo);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
    const segundo = tokenDoCampo();
    await revogar(usuario, dialogo);
    expect((await within(dialogo).findByRole("alert")).textContent).toBe(REVOGADO_COM_DUVIDA);
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
    expect((await publico(segundo)).status).toBe(404);

    // A terceira é cancelada, com a criação e a revogação confirmadas.
    const terceira = segurar("post", undefined, { once: true });
    await criar(usuario, dialogo);
    await waitFor(() => expect(terceira.chegaram).toBe(1));
    await fechar(usuario);
    terceira.soltar();
    expect(await screen.findByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("alert").textContent).toBe(CANCELAMENTO_SEM_CONFIRMACAO);

    // A primeira é gravada, enfim. Revogado o link dela, não resta dúvida.
    const token = await gravarAtrasada(ID_DEMO);
    await passar(5000);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(tokenDoCampo()).toBe(token);
    expect(within(dialogo).getByRole("alert").textContent).toBe(OUTRO_LINK);
    await revogar(usuario, dialogo);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect((await publico(token)).status).toBe(404);
  });

  it("o link que a pessoa já viu não avisa, mesmo com outra criação ainda sem resposta", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const perdida = perderACriacao();
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await criar(usuario, dialogo);
    perdida.falhar();
    await within(dialogo).findByText(SEM_CONFIRMACAO);
    await criar(usuario, dialogo);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await passar(10_000);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("o link que nasce depois de uma revogação confirmada também avisa, até ser visto", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const perdida = perderACriacao();
    renderizar(<NaConversa id={ID_DEMO} />);
    let dialogo = await abrir(usuario);
    await criar(usuario, dialogo);
    perdida.falhar();
    await within(dialogo).findByText(SEM_CONFIRMACAO);
    await criar(usuario, dialogo);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    await revogar(usuario, dialogo);
    await within(dialogo).findByText(REVOGADO_COM_DUVIDA);
    await fechar(usuario);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);

    const token = await gravarAtrasada(ID_DEMO);
    await passar(PRAZO_MS + 10_000);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    dialogo = await abrir(usuario);
    expect(tokenDoCampo()).toBe(token);
    expect(within(dialogo).getByRole("alert").textContent).toBe(OUTRO_LINK);
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("com o link revogado aqui, o que foi criado em outra aba também avisa", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    let dialogo = await abrir(usuario);
    await revogar(usuario, dialogo);
    await within(dialogo).findByText(REVOGADO);
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    const outro = await gravarAtrasada(ID_COMPARTILHADA);
    dialogo = await abrir(usuario);
    expect((await within(dialogo).findByRole("alert")).textContent).toBe(OUTRO_LINK);
    expect(tokenDoCampo()).toBe(outro);
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("com duas criações sem resposta, o link que aparece encerra a dúvida de uma só", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    for (let vez = 0; vez < 2; vez += 1) {
      const criacao = perderACriacao();
      await criar(usuario, dialogo);
      await criacao.chegou();
      criacao.falhar();
      await within(dialogo).findByText(SEM_CONFIRMACAO);
    }
    // Uma só, por mais vezes que se peça para revogar o mesmo link.
    for (const desfecho of [REVOGADO_COM_DUVIDA, REVOGADO]) {
      await gravarAtrasada(ID_DEMO);
      await passar(5000);
      await within(dialogo).findByRole("textbox", { name: "Link público" });
      servidor.use(http.delete(ROTA, () => erroDaApi(429, "muitos_pedidos"), { once: true }));
      await revogar(usuario, dialogo);
      await within(dialogo).findByText(REVOGACAO_FALHOU);
      await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
      await within(dialogo).findByText(desfecho);
    }
  });

  it("entre duas criações sem resposta, a dúvida dura o prazo da mais recente", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    for (let vez = 0; vez < 2; vez += 1) {
      const criacao = perderACriacao();
      await criar(usuario, dialogo);
      await criacao.chegou();
      criacao.falhar();
      await within(dialogo).findByText(SEM_CONFIRMACAO);
      await passar(vez === 0 ? PRAZO_MS / 2 : 1000);
    }
    await gravarAtrasada(ID_DEMO);
    await passar(5000);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    await revogar(usuario, dialogo);
    await within(dialogo).findByText(REVOGADO_COM_DUVIDA);

    // O prazo da primeira acabou. O da segunda, que ainda pode ser gravada, não.
    await passar(PRAZO_MS / 2 + 10_000);
    expect(within(dialogo).getByRole("alert").textContent).toBe(REVOGADO_COM_DUVIDA);
    await passar(PRAZO_MS / 2);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a leitura que começou antes do fim do prazo não encerra a dúvida, por mais que demore", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    await cancelarSemResposta(usuario);
    await passar(PRAZO_MS - 20_000);
    let soltar = () => {};
    const solta = new Promise<void>((resolve) => (soltar = resolve));
    let chegou = false;
    servidor.use(
      http.get(
        "*/v1/conversas/:id",
        async () => {
          chegou = true;
          await solta;
        },
        { once: true },
      ),
    );
    await passar(5000);
    await waitFor(() => expect(chegou).toBe(true));
    await passar(20_000);

    // Já passou do prazo, mas ela pode ter lido a conversa antes de a criação ser gravada.
    const respondida = new Promise((resolve) => servidor.events.on("response:mocked", resolve));
    soltar();
    await respondida;
    await passar(1000);
    expect(screen.getByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    await passar(5000);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("a revogação sem resposta também pode ser gravada depois, e a tela acompanha", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.delete(ROTA, () => erroDaApi(502, "api_indisponivel"), { once: true }));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    let dialogo = await abrir(usuario);
    await revogar(usuario, dialogo);
    expect((await within(dialogo).findByRole("alert")).textContent).toBe(REVOGACAO_FALHOU);
    // Relida, a conversa ainda tem o link. Quem fecha já sabe disso.
    await passar(1000);
    expect(within(dialogo).getByRole("alert").textContent).toBe(REVOGACAO_FALHOU);
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    dialogo = await abrir(usuario);
    expect(campo()).toHaveValue(`${ORIGEM}/c/${TOKEN_COMPARTILHADO}`);
    expect(within(dialogo).queryByRole("alert")).not.toBeInTheDocument();
    await revogarAtrasada(ID_COMPARTILHADA);
    await passar(5000);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(dialogo).getByRole("button", { name: "Criar link" })).toBeVisible();

    // Passado o prazo, a conversa deixa de ser relida.
    await passar(PRAZO_MS);
    const feitos = pedidos();
    await passar(60_000);
    expect(feitos).toEqual([]);
  });

  it("se ela tira do ar um link criado depois dela, o diálogo diz que ele não vale mais", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    servidor.use(http.delete(ROTA, () => erroDaApi(502, "api_indisponivel"), { once: true }));
    renderizar(<NaConversa id={ID_COMPARTILHADA} />);
    const dialogo = await abrir(usuario);
    await revogar(usuario, dialogo);
    await within(dialogo).findByText(REVOGACAO_FALHOU);
    await usuario.click(within(dialogo).getByRole("button", { name: "Revogar link" }));
    await within(dialogo).findByText(REVOGADO);
    await criar(usuario, dialogo);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");

    await revogarAtrasada(ID_COMPARTILHADA);
    await passar(5000);
    expect((await within(dialogo).findByRole("alert")).textContent).toBe(SAIU_DO_AR);
    expect(within(dialogo).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(dialogo).getByRole("status")).toBeEmptyDOMElement();
  });

  it("o link que chega no instante em que a pessoa fecha avisa: ela não o viu", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const operacoes = vi.spyOn(MutationCache.prototype, "build");
    const criacao = segurar("post");
    renderizar(<NaConversa id={ID_DEMO} />);
    await criar(usuario, await abrir(usuario));
    await waitFor(() => expect(criacao.chegaram).toBe(1));

    // A criação termina, e a tela ainda não foi avisada: quem fecha agora vê "Criando link…".
    const naFila: (() => void)[] = [];
    notifyManager.setScheduler((avisar) => void naFila.push(avisar));
    criacao.soltar();
    await vi.waitFor(() => expect(operacoes.mock.results.at(-1)?.value.state.status).toBe("success"));
    expect(screen.getByRole("button", { name: "Criando link…" })).toBeVisible();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    notifyManager.setScheduler((avisar) => void setTimeout(avisar, 0));
    act(() => naFila.forEach((avisar) => avisar()));

    expect(await screen.findByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    const dialogo = await abrir(usuario);
    expect(within(dialogo).getByRole("status")).toHaveTextContent("Link criado.");
    expect((await publico(tokenDoCampo())).status).toBe(200);
    await fechar(usuario);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("sair da conversa e voltar não encerra a dúvida, e ela não passa para outra conversa", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const tela = renderizar(<NaConversa key="a" id={ID_DEMO} />);
    await cancelarSemResposta(usuario);
    tela.rerender(<NaConversa key="b" id={ID_COMPARTILHADA} />);
    await screen.findByRole("button", { name: "Compartilhar" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    tela.rerender(<NaConversa key="c" id={ID_DEMO} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(FORA_DO_DIALOGO);
    const token = await gravarAtrasada(ID_DEMO);
    const dialogo = await abrir(usuario);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    expect(tokenDoCampo()).toBe(token);
    expect(within(dialogo).getByRole("alert").textContent).toBe(CANCELAMENTO_FALHOU);
  });

  it("a dúvida que já acabou não volta, por mais que a pessoa demore a voltar à conversa", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const tela = renderizar(<NaConversa key="a" id={ID_DEMO} />);
    await cancelarSemResposta(usuario);
    await passar(PRAZO_MS + 10_000);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());

    tela.rerender(<p>Outra tela</p>);
    await passar(30 * 60_000);
    tela.rerender(<NaConversa key="b" id={ID_DEMO} />);
    await screen.findByRole("button", { name: "Compartilhar" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("sem dúvida, a conversa não é relida de tempos em tempos", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    renderizar(<NaConversa id={ID_DEMO} />);
    const dialogo = await abrir(usuario);
    await criar(usuario, dialogo);
    await within(dialogo).findByRole("textbox", { name: "Link público" });
    await revogar(usuario, dialogo);
    await waitFor(() => expect(within(dialogo).getByRole("status")).toHaveTextContent(REVOGADO));
    await passar(1000);
    const feitos = pedidos();
    await passar(60_000);
    expect(feitos).toEqual([]);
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

  it("com o diálogo fechado, nada começa: a tecla a mais enquanto ele sai é de quem desistiu", async () => {
    const usuario = userEvent.setup(SEM_PAUSA);
    const feitos = pedidos();
    renderizar(<Acoes conversa={conversaDeExemplo(ID_COMPARTILHADA, AGORA)!} />);
    for (const nome of ["criar", "abrir", "fechar", "criar", "revogar", "abrir", "revogar"]) {
      await usuario.click(screen.getByRole("button", { name: nome }));
    }
    await waitFor(async () => expect((await publico(TOKEN_COMPARTILHADO)).status).toBe(404));
    expect(mutacoes(feitos)).toEqual([`DELETE /v1/conversas/${ID_COMPARTILHADA}/compartilhar`]);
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
    servidor.use(http.post(ROTA, () => erroDaApi(429, "muitas_tentativas"), { once: true }));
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
