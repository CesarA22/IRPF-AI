import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, conversasDeExemplo, ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { TelaConversa } from "@/components/conversa/tela-conversa";
import { api, definirCsrf } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import { aplicarTitulo } from "@/lib/chat/cache";
import {
  anotarPedidos,
  aviso,
  comAnimacaoDeSaida,
  controlarLargura,
  erro,
  linkDe,
  lista,
  nomes,
  opcoesDe,
  passar,
  segurar,
  semAviso,
  tela,
  usuario,
} from "@/test/barra";
import { ouvirAnuncios, renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useParams: () => ({}), useRouter: () => router }));

const NOME = "Tipos de ativo por contribuinte";
const VIZINHA = "Cálculo do imposto devido";
const DE_ANTES = ["Carnê-leão de aluguéis", "Conferência do informe de rendimentos"];
const GUARDAR = `PATCH /api/v1/conversas/${ID_DEMO}`;
/** O que se diz de uma conversa leva o nome dela, no aviso e no que o leitor de tela ouve. */
const de = (nome: string, texto: string) => `${texto} ${nome}`;
const DA_PARA_DESFAZER = "Conversa arquivada. Dá para desfazer no fim da lista.";
const ARQUIVADA = de(NOME, DA_PARA_DESFAZER);
const NAO_CONFIRMOU = de(NOME, "Arquivamento não confirmado.");
const NAO_VOLTOU = de(NOME, "Não foi possível confirmar a volta.");

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(AGORA);
  definirCsrf(CSRF_MOCK);
});

const linha = (nome = NOME) => screen.getByRole("link", { name: nome }).closest("li")!;
const botaoArquivadas = () => screen.getByRole("button", { name: "Arquivadas" });
const abrirArquivadas = () => usuario.click(botaoArquivadas());
const abrirMenu = () => usuario.click(screen.getByRole("button", { name: "Abrir menu" }));
const voltar = () => usuario.click(screen.getByRole("button", { name: "Voltar para as conversas" }));

async function escolher(nome: string, acao: string) {
  await linkDe(nome);
  await usuario.click(opcoesDe(nome));
  await usuario.click(await screen.findByRole("menuitem", { name: acao }));
}
/** Arquiva pelo mouse e espera a conversa sair da lista. */
async function arquivar(nome = NOME) {
  await escolher(nome, "Arquivar");
  await waitFor(() => expect(nomes()).not.toContain(nome));
}

/** Do link da conversa ao menu dela, só com o teclado. */
async function arquivarPeloTeclado(nome = NOME) {
  (await linkDe(nome)).focus();
  await usuario.tab();
  await usuario.keyboard("{Enter}{ArrowDown}");
  expect(screen.getByRole("menuitem", { name: "Arquivar" })).toHaveFocus();
  await usuario.keyboard("{Enter}");
}

describe("arquivar a conversa", () => {
  it("pelo teclado: ela sai da lista, o foco vai para o aviso, e desfazer a devolve ao lugar", async () => {
    const pedidos = anotarPedidos();
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await linkDe(NOME);
    const antes = nomes();
    await arquivarPeloTeclado();

    // No aviso, e não no botão: um Enter a mais não desfaz.
    await waitFor(() => expect(aviso()).toHaveFocus());
    expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada."));
    await usuario.keyboard("{Enter}");
    await waitFor(() => expect(nomes()).toEqual(antes.filter((nome) => nome !== NOME)));
    expect(aviso()).toHaveFocus();
    expect(pedidos).toEqual([GUARDAR]);

    await usuario.tab();
    await usuario.keyboard("{Enter}");
    await waitFor(async () => expect(await linkDe(NOME)).toHaveFocus());
    expect(nomes()).toEqual(antes);
    semAviso();
    expect(pedidos).toEqual([GUARDAR, GUARDAR]);
    expect(ouvidos).toEqual([de(NOME, "Conversa desarquivada.")]);
  });

  it("pelo mouse: o foco fica na lista, o leitor de tela ouve, e o aviso sai em 5 s", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await arquivar();
    expect(lista()).toHaveFocus();
    await waitFor(() => expect(ouvidos).toEqual([ARQUIVADA]));
    await passar(4_500);
    expect(aviso()).toBeInTheDocument();
    await passar(1_000);
    semAviso();
    expect(nomes()).not.toContain(NOME);
  });

  it("até a resposta, a linha fica no lugar com o foco; quem foi para outro lugar continua lá", async () => {
    const pedidos = anotarPedidos();
    const soltar = segurar("patch", "*/v1/conversas/:id");
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await escolher(NOME, "Arquivar");
    await waitFor(() => expect(linha()).toHaveAttribute("aria-busy", "true"));
    expect(linha(VIZINHA)).toHaveAttribute("aria-busy", "false");
    expect(opcoesDe(NOME)).toHaveFocus();
    semAviso();
    // De novo, com o pedido no ar: não é outra tentativa, nem outro aviso.
    await escolher(NOME, "Arquivar");
    act(() => opcoesDe(VIZINHA).focus());
    soltar();
    await waitFor(() => expect(nomes()).not.toContain(NOME));
    expect(opcoesDe(VIZINHA)).toHaveFocus();
    expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada."));
    expect(ouvidos).toEqual([ARQUIVADA]);
    expect(pedidos).toEqual([GUARDAR]);
  });

  it("quem clicou no texto da conversa enquanto a resposta não vinha continua nele", async () => {
    const soltar = segurar("patch", "*/v1/conversas/:id");
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await escolher(NOME, "Arquivar");
    await waitFor(() => expect(linha()).toHaveAttribute("aria-busy", "true"));
    // O clique no que não recebe foco o tira de onde estava.
    act(() => opcoesDe(NOME).blur());
    soltar();
    await waitFor(() => expect(ouvidos).toEqual([ARQUIVADA]));
    expect(document.body).toHaveFocus();
  });

  it("com o menu da própria linha aberto quando a resposta chega, o foco não se perde com ela", async () => {
    const soltar = segurar("patch", "*/v1/conversas/:id");
    renderizar(tela());
    await arquivarPeloTeclado();
    await waitFor(() => expect(opcoesDe(NOME)).toHaveFocus());
    await usuario.keyboard("{Enter}");
    expect(await screen.findByRole("menuitem", { name: "Renomear" })).toHaveFocus();
    soltar();
    await waitFor(() => expect(aviso()).toHaveFocus());
    await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
    expect(aviso()).toHaveFocus();
  });

  it("quem ficou sem foco enquanto a resposta não vinha é levado ao aviso", async () => {
    const soltar = segurar("patch", "*/v1/conversas/:id");
    renderizar(tela());
    await arquivarPeloTeclado();
    await waitFor(() => expect(linha()).toHaveAttribute("aria-busy", "true"));
    // Uma releitura da lista já sem ela leva a linha, e o foco cai na página.
    act(() => opcoesDe(NOME).blur());
    expect(document.body).toHaveFocus();
    soltar();
    await waitFor(() => expect(aviso()).toHaveFocus());
  });

  it("sem confirmação, ela fica na lista, o aviso diz, e dá para tentar de novo por ele", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    servidor.use(http.patch("*/v1/conversas/:id", () => erro(502, "api_indisponivel")));
    await escolher(NOME, "Arquivar");
    const repetir = await screen.findByRole("button", { name: "Tentar de novo" });
    expect(aviso()).toHaveAccessibleName(NAO_CONFIRMOU);
    expect(ouvidos).toEqual([NAO_CONFIRMOU]);
    expect(opcoesDe(NOME)).toHaveFocus();
    expect(linha()).toHaveAttribute("aria-busy", "false");

    servidor.resetHandlers();
    const soltar = segurar("patch", "*/v1/conversas/:id");
    act(() => repetir.focus());
    await usuario.keyboard("{Enter}");
    expect(screen.getByRole("button", { name: "Tentando…" })).toHaveAttribute("aria-busy", "true");
    soltar();
    await waitFor(() => expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada.")));
    // O botão agora desfaz, e o foco sai dele: um Enter a mais não desfaz.
    expect(aviso()).toHaveFocus();
    await waitFor(() => expect(nomes()).not.toContain(NOME));
  });

  it("quem aperta o botão do aviso e só solta depois de ele mudar não faz o que ele passou a dizer", async () => {
    const pedidos = anotarPedidos();
    renderizar(tela());
    servidor.use(http.patch("*/v1/conversas/:id", () => erro(502, "api_indisponivel"), { once: true }));
    await escolher(NOME, "Arquivar");
    const botao = await screen.findByRole("button", { name: "Tentar de novo" });
    const soltar = segurar("patch", "*/v1/conversas/:id");
    await usuario.click(botao);
    expect(botao).toHaveTextContent("Tentando…");
    fireEvent.pointerDown(botao);
    soltar();
    await waitFor(() => expect(botao).toHaveTextContent("Desfazer"));
    fireEvent.click(botao, { detail: 1 });
    await passar(1_000);
    expect(pedidos).toEqual([GUARDAR, GUARDAR]);
    expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada."));

    // O toque que começa depois é outro, e o leitor de tela não tem toque.
    fireEvent.pointerDown(botao);
    fireEvent.click(botao, { detail: 1 });
    expect(await linkDe(NOME)).toBeInTheDocument();
    expect(pedidos).toHaveLength(3);
  });

  it("o desfazer que falha é dito uma vez, e a nova tentativa a devolve", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await arquivar();
    servidor.use(http.patch("*/v1/conversas/:id", () => erro(502, "api_indisponivel"), { once: true }));
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    const repetir = await screen.findByRole("button", { name: "Tentar de novo" });
    expect(aviso()).toHaveAccessibleName(NAO_VOLTOU);
    expect(nomes()).not.toContain(NOME);

    await usuario.click(repetir);
    expect(await linkDe(NOME)).toBeInTheDocument();
    semAviso();
    expect(ouvidos).toEqual([ARQUIVADA, NAO_VOLTOU, de(NOME, "Conversa desarquivada.")]);
  });

  it("com a nova tentativa no ar, o aviso espera a resposta sem ninguém nele, e Esc só sai dele", async () => {
    renderizar(tela());
    servidor.use(http.patch("*/v1/conversas/:id", () => erro(502, "api_indisponivel"), { once: true }));
    await escolher(NOME, "Arquivar");
    const repetir = await screen.findByRole("button", { name: "Tentar de novo" });
    const soltar = segurar("patch", "*/v1/conversas/:id");
    act(() => repetir.focus());
    await usuario.keyboard("{Enter}{Escape}");
    expect(await linkDe(NOME)).not.toHaveFocus();
    expect(lista()).toHaveFocus();
    await passar(10_000);
    expect(aviso()).toHaveAccessibleName(NAO_CONFIRMOU);
    soltar();
    await waitFor(() => expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada.")));
    await passar(5_500);
    semAviso();
  });

  it("uma leitura da lista que começou antes não a traz de volta", async () => {
    const { queryClient } = renderizar(tela());
    await linkDe(NOME);
    const itens = conversasDeExemplo(AGORA).filter((c) => !c.arquivada);
    let responder = () => {};
    servidor.use(
      http.get(
        "*/v1/conversas",
        async () => {
          await new Promise<void>((resolver) => (responder = resolver));
          return HttpResponse.json({ itens, proximo_cursor: null });
        },
        { once: true },
      ),
    );
    const vistos: boolean[] = [];
    void queryClient.invalidateQueries({ queryKey: chaves.lista(false) });
    await arquivar();
    const observador = new MutationObserver(() => vistos.push(nomes().includes(NOME)));
    observador.observe(lista(), { childList: true, subtree: true });
    responder();
    await waitFor(() => expect(queryClient.isFetching({ queryKey: ["conversas"] })).toBe(0));
    expect(nomes()).toContain(VIZINHA);
    expect(nomes()).not.toContain(NOME);
    expect(vistos).not.toContain(true);
  });
});

describe("um pedido enquanto o outro não terminou", () => {
  const naOrdem = () => screen.queryAllByRole("group").map((um) => um.dataset.aviso);
  const ID_VIZINHA = conversasDeExemplo(AGORA).find(({ titulo }) => titulo === VIZINHA)!.id;
  const desfazer = (nome: string) => within(aviso(nome)).getByRole("button", { name: "Desfazer" });

  it("duas conversas: a resposta que chega depois não tira ninguém do aviso da outra", async () => {
    const soltar = segurar("patch", `*/v1/conversas/${ID_DEMO}`);
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await escolher(NOME, "Arquivar");
    await arquivarPeloTeclado(VIZINHA);
    await waitFor(() => expect(aviso(VIZINHA)).toHaveFocus());
    act(() => desfazer(VIZINHA).focus());
    soltar();
    await waitFor(() => expect(naOrdem()).toEqual([ID_DEMO, ID_VIZINHA]));
    expect(ouvidos).toEqual([ARQUIVADA]);
    await passar(10_000);
    expect(desfazer(VIZINHA)).toHaveFocus();
    await usuario.keyboard("{Enter}");
    expect(await linkDe(VIZINHA)).toHaveFocus();
    await waitFor(() => expect(naOrdem()).toEqual([ID_DEMO]));
    await usuario.click(desfazer(NOME));
    expect(await linkDe(NOME)).toHaveFocus();
    expect(ouvidos.slice(1)).toEqual([VIZINHA, NOME].map((nome) => de(nome, "Conversa desarquivada.")));
  });

  it("a mesma conversa, arquivada e logo excluída: o aviso dela passa a dizer o que aconteceu por último", async () => {
    const pedidos = anotarPedidos();
    const soltar = segurar("patch", "*/v1/conversas/:id");
    renderizar(tela());
    await escolher(NOME, "Arquivar");
    await escolher(NOME, "Excluir");
    await usuario.click(await screen.findByRole("button", { name: "Excluir conversa" }));
    // A exclusão espera a vez dela.
    expect(await screen.findByRole("button", { name: "Excluindo…" })).toBeInTheDocument();
    expect(pedidos).toEqual([GUARDAR]);
    soltar();
    await waitFor(() => expect(naOrdem()).toEqual([ID_DEMO]));
    await waitFor(() => expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa excluída.")));
    expect(pedidos).toEqual([GUARDAR, `DELETE /api/v1/conversas/${ID_DEMO}`]);
    // Ela volta ao lugar de onde a última saída a tirou: as arquivadas.
    await usuario.click(desfazer(NOME));
    await waitFor(semAviso);
    expect(nomes()).not.toContain(NOME);
    await abrirArquivadas();
    await waitFor(() => expect(nomes()).toContain(NOME));
  });

  it("a exclusão que falha devolve o aviso do arquivamento, com o tempo inteiro", async () => {
    renderizar(tela());
    await linkDe(NOME);
    await arquivar();
    await abrirArquivadas();
    await escolher(NOME, "Excluir");
    servidor.use(http.delete("*/v1/conversas/:id", () => erro(503, "api_indisponivel")));
    const soltar = segurar("delete", "*/v1/conversas/:id");
    await usuario.click(await screen.findByRole("button", { name: "Excluir conversa" }));
    await passar(10_000);
    soltar();
    const voltarSem = screen.getByRole("button", { name: "Voltar" });
    await waitFor(() => expect(voltarSem).toBeEnabled());
    await usuario.click(voltarSem);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada."));
    await passar(5_500);
    semAviso();
  });
});

describe("a última conversa da página carregada, com outras depois dela", () => {
  const ID_VIZINHA = conversasDeExemplo(AGORA).find(({ titulo }) => titulo === VIZINHA)!.id;
  /** A lista tem outra página, e estas são as da primeira. */
  const comMais = (...nomes: string[]) => {
    const itens = conversasDeExemplo(AGORA).filter(({ titulo }) => nomes.includes(titulo));
    return http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: "2" }));
  };

  it("desfazer a devolve ao lugar na hora, com a releitura ainda no ar, e a releitura não a tira", async () => {
    servidor.use(comMais(NOME, VIZINHA));
    renderizar(tela());
    await linkDe(VIZINHA);
    const leitura = Promise.withResolvers<void>();
    // Feita com a conversa arquivada: no lugar dela está a que vem depois.
    servidor.use(comMais(NOME, "Pendências do dossiê CT-001"));
    servidor.use(http.get("*/v1/conversas", () => leitura.promise.then(() => undefined), { once: true }));
    await arquivar(VIZINHA);
    expect(nomes()).toEqual([NOME]);
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await linkDe(VIZINHA)).toHaveFocus();
    expect(nomes()).toEqual([NOME, VIZINHA]);
    servidor.use(comMais(NOME, VIZINHA));
    leitura.resolve();
    await passar(50);
    expect(nomes()).toEqual([NOME, VIZINHA]);
    expect(await linkDe(VIZINHA)).toHaveFocus();
  });

  it("a página dela, lida antes de ela ser arquivada, ganha a marca mesmo com a lista por reler", async () => {
    servidor.use(comMais(NOME, VIZINHA));
    const { rerender } = renderizar(tela());
    await arquivar(VIZINHA);
    servidor.use(http.get("*/v1/conversas", () => new Promise<never>(() => {})));
    const inicial = conversaDeExemplo(ID_VIZINHA, AGORA);
    rerender(tela({ conversa: <TelaConversa id={ID_VIZINHA} inicial={inicial} /> }));
    await waitFor(() =>
      expect(within(screen.getByRole("banner")).getByText("Arquivada")).toBeInTheDocument(),
    );
  });
});

describe("a gaveta fecha com o pedido no ar, e a resposta chega enquanto ela sai da tela", () => {
  it.each([
    ["pelo teclado", arquivarPeloTeclado],
    ["pelo ponteiro", () => escolher(NOME, "Arquivar")],
  ])("%s: a saída é dita uma vez, e o foco volta a quem a abriu", async (_, pedir) => {
    controlarLargura()(false);
    const terminar = comAnimacaoDeSaida('[role="dialog"]');
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await abrirMenu();
    const soltar = segurar("patch", "*/v1/conversas/:id");
    await pedir();
    await waitFor(() => expect(linha()).toHaveAttribute("aria-busy", "true"));
    await usuario.keyboard("{Escape}");
    expect(screen.getByRole("dialog", { hidden: true })).toHaveAttribute("data-state", "closed");
    soltar();
    await waitFor(() => expect(ouvidos).toEqual([ARQUIVADA]));
    // O aviso está nela, inerte. Quem devolve o foco é a gaveta, quando sai da página.
    expect(document.querySelector("[inert] [data-aviso]")).toBeInTheDocument();
    expect(document.body).toHaveFocus();
    terminar();
    await waitFor(() => expect(screen.getByRole("button", { name: "Abrir menu" })).toHaveFocus());

    await abrirMenu();
    expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada."));
    await passar(1_000);
    expect(ouvidos).toEqual([ARQUIVADA]);
  });
});

describe("a janela muda de largura com o pedido em curso", () => {
  it("da barra para o menu fechado: a saída é dita uma vez, e o menu oferece o desfazer", async () => {
    const largura = controlarLargura();
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    const soltar = segurar("patch", "*/v1/conversas/:id");
    await arquivarPeloTeclado();
    await waitFor(() => expect(linha()).toHaveAttribute("aria-busy", "true"));
    largura(false);
    // O navegador tira o foco do que deixou de aparecer.
    act(() => (document.activeElement as HTMLElement).blur());
    soltar();
    await waitFor(() => expect(ouvidos).toEqual([ARQUIVADA]));
    semAviso();
    await abrirMenu();
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await linkDe(NOME)).toHaveFocus();
  });

  it("do menu para a barra: a falha é dita uma vez, e o aviso com a nova tentativa está nela", async () => {
    const largura = controlarLargura();
    largura(false);
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await abrirMenu();
    servidor.use(http.patch("*/v1/conversas/:id", () => erro(502, "api_indisponivel"), { once: true }));
    const soltar = segurar("patch", "*/v1/conversas/:id");
    await escolher(NOME, "Arquivar");
    await waitFor(() => expect(linha()).toHaveAttribute("aria-busy", "true"));
    largura(true);
    expect(linha()).toHaveAttribute("aria-busy", "true");
    soltar();
    await waitFor(() => expect(ouvidos).toEqual([NAO_CONFIRMOU]));
    await usuario.click(screen.getByRole("button", { name: "Tentar de novo" }));
    await waitFor(() => expect(nomes()).not.toContain(NOME));
    expect(ouvidos).toEqual([NAO_CONFIRMOU, ARQUIVADA]);
  });
});

describe("desarquivar a conversa", () => {
  it("a que acabou de sair é a primeira da lista das arquivadas", async () => {
    renderizar(tela());
    await arquivar();
    await abrirArquivadas();
    await waitFor(() => expect(nomes()).toEqual([NOME, ...DE_ANTES]));
  });

  it("devolve a conversa à lista principal, e desfazer a arquiva de novo", async () => {
    renderizar(tela());
    await linkDe(NOME);
    await abrirArquivadas();
    const [primeira] = DE_ANTES as [string, string];
    await escolher(primeira, "Desarquivar");
    await waitFor(() => expect(nomes()).toEqual(DE_ANTES.slice(1)));
    expect(aviso()).toHaveAccessibleName(de(primeira, "Conversa desarquivada."));
    await voltar();
    expect(nomes()).toContain(primeira);

    // O aviso ainda está na tela, mas a conversa sai de outra lista: o foco fica nesta.
    const ouvidos = ouvirAnuncios();
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    await waitFor(() => expect(lista()).toHaveFocus());
    expect(nomes()).not.toContain(primeira);
    semAviso();
    await waitFor(() => expect(ouvidos).toEqual([de(primeira, "Conversa arquivada.")]));
  });

  it("sem confirmação, ela fica na lista e o aviso diz", async () => {
    renderizar(tela());
    await linkDe(NOME);
    await abrirArquivadas();
    servidor.use(http.patch("*/v1/conversas/:id", () => HttpResponse.error()));
    await escolher(DE_ANTES[0]!, "Desarquivar");
    await screen.findByRole("button", { name: "Tentar de novo" });
    expect(aviso()).toHaveAccessibleName(de(DE_ANTES[0]!, "Desarquivamento não confirmado."));
    expect(nomes()).toEqual(DE_ANTES);
  });
});

describe("a tela da conversa que se arquiva", () => {
  const conversa = <TelaConversa id={ID_DEMO} />;
  const marca = () => within(screen.getByRole("banner")).queryByText("Arquivada");

  it("passa a dizer que ela está arquivada, e desfazer tira a marca", async () => {
    renderizar(tela({ conversa }));
    await screen.findByRole("article", { name: "Resposta do assistente" });
    expect(marca()).not.toBeInTheDocument();
    await arquivar();
    await waitFor(() => expect(marca()).toBeInTheDocument());
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Tipos de ativo por contribuinte$/);
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    await waitFor(() => expect(marca()).not.toBeInTheDocument());
  });

  describe("ganha outro nome com o aviso na tela", () => {
    const NOVO = "Assunto da conversa";

    /** `releitura`: a da conversa, que o arquivamento pede. */
    async function arquivarAberta(releitura: () => Response | Promise<never>) {
      const { queryClient } = renderizar(tela({ conversa }));
      await screen.findByRole("article", { name: "Resposta do assistente" });
      servidor.use(http.get("*/v1/conversas/:id", releitura));
      await arquivar();
      return queryClient;
    }
    async function oNovoNosDois() {
      const noAviso = de(NOVO, "Conversa arquivada.");
      await waitFor(() => expect(aviso()).toHaveAccessibleName(noAviso));
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(new RegExp(`^${NOVO}$`));
    }

    it("o do título automático, que chega depois: o aviso diz o mesmo que a tela", async () => {
      const queryClient = await arquivarAberta(() => new Promise(() => {}));
      expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa arquivada."));
      act(() => aplicarTitulo(queryClient, ID_DEMO, NOVO, false));
      await oNovoNosDois();
    });

    it("o que a pessoa deu em outra aba, e a releitura traz: também", async () => {
      const deOutraAba = { ...conversaDeExemplo(ID_DEMO, AGORA), titulo: NOVO, arquivada: true };
      await arquivarAberta(() => HttpResponse.json(deOutraAba));
      await oNovoNosDois();
    });
  });

  describe("renomeada com o pedido no ar, e a resposta dele traz o nome de antes", () => {
    const NOVO = "Título confirmado";
    const COMO_ERA = conversasDeExemplo(AGORA).find(({ id }) => id === ID_DEMO)!;

    async function renomear() {
      await escolher(NOME, "Renomear");
      const campo = await screen.findByRole("textbox", { name: "Nome da conversa" });
      await usuario.clear(campo);
      await usuario.type(campo, `${NOVO}{Enter}`);
    }

    async function renomearComArquivamentoNoAr() {
      const solto = Promise.withResolvers<void>();
      servidor.use(
        http.patch("*/v1/conversas/:id", async ({ request }) => {
          const { arquivada } = (await request.clone().json()) as { arquivada?: boolean };
          if (arquivada === undefined) return undefined; // o nome segue para o handler padrão
          await solto.promise;
          return HttpResponse.json({ ...COMO_ERA, arquivada });
        }),
      );
      await escolher(NOME, "Arquivar");
      await renomear();
      await linkDe(NOVO);
      return solto.resolve;
    }

    it("a tela, o aviso e o que se ouve ficam com o confirmado, mesmo que nenhuma releitura chegue", async () => {
      renderizar(tela({ conversa }));
      await screen.findByRole("article", { name: "Resposta do assistente" });
      const ouvidos = ouvirAnuncios();
      servidor.use(http.get("*/v1/conversas/:id", () => erro(503, "api_indisponivel")));
      const soltar = await renomearComArquivamentoNoAr();
      const h1 = () => screen.getByRole("heading", { level: 1 });
      await waitFor(() => expect(h1()).toHaveTextContent(new RegExp(`^${NOVO}$`)));
      soltar();
      await waitFor(() => expect(marca()).toBeInTheDocument());
      expect(h1()).toHaveTextContent(new RegExp(`^${NOVO}$`));
      expect(aviso()).toHaveAccessibleName(de(NOVO, "Conversa arquivada."));
      await waitFor(() => expect(ouvidos.at(-1)).toBe(de(NOVO, DA_PARA_DESFAZER)));
      await passar(100);
      expect(h1()).toHaveTextContent(new RegExp(`^${NOVO}$`));
    });

    it("sem ela aberta, o aviso e o que se ouve também", async () => {
      renderizar(tela());
      const ouvidos = ouvirAnuncios();
      const soltar = await renomearComArquivamentoNoAr();
      soltar();
      await waitFor(() => expect(ouvidos.at(-1)).toBe(de(NOVO, DA_PARA_DESFAZER)));
      expect(aviso()).toHaveAccessibleName(de(NOVO, "Conversa arquivada."));
    });

    it("ela vai para as arquivadas com o confirmado", async () => {
      renderizar(tela());
      await linkDe(NOME);
      await abrirArquivadas();
      await linkDe(DE_ANTES[0]!);
      await voltar();
      const soltar = await renomearComArquivamentoNoAr();
      servidor.use(http.get("*/v1/conversas", () => new Promise<never>(() => {})));
      soltar();
      await waitFor(() => expect(nomes()).not.toContain(NOVO));
      await abrirArquivadas();
      expect(nomes()).toEqual([NOVO, ...DE_ANTES]);
    });

    it("confirmada com o desfazer no ar: o aviso e o que se ouve na volta têm o nome novo", async () => {
      const [nome, ida, volta] = [0, 1, 2].map(() => Promise.withResolvers<void>()) as [
        PromiseWithResolvers<void>,
        PromiseWithResolvers<void>,
        PromiseWithResolvers<void>,
      ];
      servidor.use(
        http.patch("*/v1/conversas/:id", async ({ request }) => {
          const { arquivada } = (await request.clone().json()) as { arquivada?: boolean };
          await (arquivada === undefined ? nome : arquivada ? ida : volta).promise;
          return undefined; // segue para o handler padrão
        }),
      );
      renderizar(tela());
      const ouvidos = ouvirAnuncios();
      await escolher(NOME, "Arquivar");
      await renomear();
      ida.resolve();
      await usuario.click(await screen.findByRole("button", { name: "Desfazer" }));
      nome.resolve();
      await waitFor(() => expect(aviso()).toHaveAccessibleName(de(NOVO, "Conversa arquivada.")));
      volta.resolve();
      await waitFor(async () => expect(await linkDe(NOVO)).toHaveFocus());
      await waitFor(() => expect(ouvidos.at(-1)).toBe(de(NOVO, "Conversa desarquivada.")));
    });
  });

  describe("a página lida antes de ela ser arquivada, que chega depois", () => {
    const daPagina = <TelaConversa id={ID_DEMO} inicial={conversaDeExemplo(ID_DEMO, AGORA)} />;

    it("já entra com a marca, se a lista das arquivadas foi aberta", async () => {
      const { rerender } = renderizar(tela());
      await arquivar();
      await abrirArquivadas();
      await linkDe(NOME);
      rerender(tela({ conversa: daPagina }));
      expect(marca()).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(50));
      expect(marca()).toBeInTheDocument();
    });

    it("ganha a marca com a releitura, se não foi", async () => {
      const { rerender } = renderizar(tela());
      await arquivar();
      rerender(tela({ conversa: daPagina }));
      await waitFor(() => expect(marca()).toBeInTheDocument());
    });
  });

  describe("que o navegador lê pela primeira vez, com a leitura no ar desde antes de ela mudar de lista", () => {
    const ARQUIVADA_ANTES = { id: "c5d4e7f6a8b9c03f2a1f7e6d5c4b3a2f", nome: DE_ANTES[0]! };
    const h1 = (nome: string) => screen.findByRole("heading", { level: 1, name: nome });

    /**
     * A página sem a leitura do servidor. A primeira leitura do navegador só chega depois de `soltar`, com o
     * que a API tinha quando ela saiu. As seguintes ficam no ar: o que a tela mostrar não vem delas.
     */
    function abrirSemLer(id: string, lida = conversaDeExemplo(id, AGORA)) {
      const solta = Promise.withResolvers<void>();
      let leituras = 0;
      servidor.use(
        http.get(`*/v1/conversas/${id}`, async () => {
          if (++leituras > 1) return new Promise<never>(() => {});
          await solta.promise;
          return HttpResponse.json(lida);
        }),
      );
      renderizar(tela({ conversa: <TelaConversa id={id} inicial={null} /> }));
      return { soltar: solta.resolve, leituras: () => leituras };
    }

    it("arquivada: a página chega com a marca, e é relida", async () => {
      const { soltar, leituras } = abrirSemLer(ID_DEMO);
      await arquivar();
      await waitFor(() => expect(leituras()).toBe(1));
      soltar();
      await h1(NOME);
      expect(marca()).toBeInTheDocument();
      expect(screen.getByRole("article", { name: "Resposta do assistente" })).toBeInTheDocument();
      await waitFor(() => expect(leituras()).toBe(2));
      await passar(100);
      expect(marca()).toBeInTheDocument();
      expect(leituras()).toBe(2);
    });

    it("desarquivada: a página chega sem a marca, e é relida", async () => {
      const { soltar, leituras } = abrirSemLer(ARQUIVADA_ANTES.id);
      await linkDe(NOME);
      await abrirArquivadas();
      await escolher(ARQUIVADA_ANTES.nome, "Desarquivar");
      await waitFor(() => expect(nomes()).not.toContain(ARQUIVADA_ANTES.nome));
      soltar();
      await h1(ARQUIVADA_ANTES.nome);
      expect(marca()).not.toBeInTheDocument();
      await waitFor(() => expect(leituras()).toBe(2));
      await passar(100);
      expect(marca()).not.toBeInTheDocument();
    });

    it.each([
      ["arquivar", ID_DEMO, NOME, false],
      ["desarquivar", ARQUIVADA_ANTES.id, ARQUIVADA_ANTES.nome, true],
    ] as const)(
      "%s sem confirmação: a página chega como a leitura a viu, e é relida",
      async (acao, id, nome, arquivada) => {
        const { soltar, leituras } = abrirSemLer(id);
        // A API pode ter feito a mudança: a resposta é que não chegou.
        servidor.use(http.patch("*/v1/conversas/:id", () => erro(502, "api_indisponivel")));
        await linkDe(NOME);
        if (arquivada) await abrirArquivadas();
        await escolher(nome, arquivada ? "Desarquivar" : "Arquivar");
        await screen.findByRole("button", { name: "Tentar de novo" });
        expect(leituras()).toBe(1);
        soltar();
        await h1(nome);
        expect(marca() !== null, acao).toBe(arquivada);
        await waitFor(() => expect(leituras()).toBe(2));
        await passar(100);
        expect(leituras()).toBe(2);
      },
    );

    it("arquivada, devolvida e arquivada de novo: vale a última", async () => {
      const { soltar } = abrirSemLer(ID_DEMO);
      await arquivar();
      await usuario.click(await screen.findByRole("button", { name: "Desfazer" }));
      await linkDe(NOME);
      await arquivar();
      soltar();
      await h1(NOME);
      expect(marca()).toBeInTheDocument();
    });

    it("arquivada e devolvida: a página chega sem a marca", async () => {
      // A leitura passou pela API entre um pedido e o outro.
      const { soltar } = abrirSemLer(ID_DEMO, { ...conversaDeExemplo(ID_DEMO, AGORA)!, arquivada: true });
      await arquivar();
      await usuario.click(await screen.findByRole("button", { name: "Desfazer" }));
      await linkDe(NOME);
      soltar();
      await h1(NOME);
      expect(marca()).not.toBeInTheDocument();
    });
  });

  describe("com outro nome, dado em outra aba, que só a lista já tem", () => {
    const NOVO = "Título confirmado em outra aba";
    const semLeituras = (caminho: string) =>
      servidor.use(http.get(caminho, () => new Promise<never>(() => {})));

    /** A página foi lida com o nome de antes. Outra conversa sai, e a lista relida traz o novo. */
    async function comONomeSoNaLista({ deixada }: { deixada: boolean }) {
      const { rerender } = renderizar(tela({ conversa }));
      await screen.findByRole("article", { name: "Resposta do assistente" });
      if (deixada) rerender(tela());
      await api(`/v1/conversas/${ID_DEMO}`, { method: "PATCH", corpo: { titulo: NOVO } });
      await arquivar(VIZINHA);
      await linkDe(NOVO);
    }

    it.each([
      ["a página que a pessoa deixou", true],
      ["a página aberta, que ainda não foi relida", false],
    ])("%s não dá o nome de antes ao aviso, ao que se ouve, nem à linha que volta", async (_, deixada) => {
      await comONomeSoNaLista({ deixada });
      semLeituras("*/v1/conversas/:id");
      const ouvidos = ouvirAnuncios();
      await arquivar(NOVO);
      await waitFor(() => expect(ouvidos.at(-1)).toBe(de(NOVO, DA_PARA_DESFAZER)));
      expect(aviso(NOVO)).toHaveAccessibleName(de(NOVO, "Conversa arquivada."));
      await passar(100);
      expect(aviso(NOVO)).toHaveAccessibleName(de(NOVO, "Conversa arquivada."));

      // Nenhuma leitura chega: a linha volta com o que a API confirma.
      semLeituras("*/v1/conversas");
      await usuario.click(within(aviso(NOVO)).getByRole("button", { name: "Desfazer" }));
      await waitFor(() => expect(ouvidos.at(-1)).toBe(de(NOVO, "Conversa desarquivada.")));
      expect(nomes()).toContain(NOVO);
      expect(nomes()).not.toContain(NOME);
    });

    describe("e a confirmação do arquivamento demora", () => {
      const TERCEIRA = "Pendências do dossiê CT-001";

      /** A API faz o que o pedido manda, e só a entrega da resposta espera. */
      function reterAEntrega(metodo: string, id: string) {
        const feito = Promise.withResolvers<void>();
        const solta = Promise.withResolvers<void>();
        const pedir = globalThis.fetch;
        vi.spyOn(globalThis, "fetch").mockImplementation(async (entrada, opcoes) => {
          const resposta = await pedir(entrada, opcoes);
          if (opcoes?.method !== metodo || !String(entrada).endsWith(`/v1/conversas/${id}`)) return resposta;
          feito.resolve();
          await solta.promise;
          return resposta;
        });
        return { feito: feito.promise, soltar: solta.resolve };
      }

      it.each([
        ["a linha sai da lista antes, com a página aberta", { deixada: false, terceira: true }],
        ["controle, com a linha ainda na lista", { deixada: false, terceira: false }],
        ["controle, com a página que a pessoa deixou", { deixada: true, terceira: true }],
      ])("%s: o aviso e o que se ouve levam o nome que a linha tinha", async (_, { deixada, terceira }) => {
        await comONomeSoNaLista({ deixada });
        // A releitura da página não chega: o que a tela disser não vem dela.
        semLeituras("*/v1/conversas/:id");
        const ouvidos = ouvirAnuncios();
        const { feito, soltar } = reterAEntrega("PATCH", ID_DEMO);
        await escolher(NOVO, "Arquivar");
        await feito;
        // Outra conversa sai, e a lista relida já não traz esta: a API a arquivou.
        if (terceira) {
          await arquivar(TERCEIRA);
          await waitFor(() => expect(nomes()).not.toContain(NOVO));
        }
        soltar();
        await waitFor(() => expect(ouvidos).toContain(de(NOVO, DA_PARA_DESFAZER)));
        expect(aviso(NOVO)).toHaveAccessibleName(de(NOVO, "Conversa arquivada."));
        await passar(100);
        expect(aviso(NOVO)).toHaveAccessibleName(de(NOVO, "Conversa arquivada."));
        expect(ouvidos.filter((dito) => dito.endsWith(NOME))).toEqual([]);
        expect(ouvidos.filter((dito) => dito.endsWith(NOVO))).toEqual([de(NOVO, DA_PARA_DESFAZER)]);
      });
    });

    it("a página aberta é relida, e aí o aviso e ela dizem o mesmo", async () => {
      await comONomeSoNaLista({ deixada: false });
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(new RegExp(`^${NOME}$`));
      await arquivar(NOVO);
      await screen.findByRole("heading", { level: 1, name: NOVO });
      expect(aviso(NOVO)).toHaveAccessibleName(de(NOVO, "Conversa arquivada."));
    });
  });
});
