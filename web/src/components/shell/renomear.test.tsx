import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { InfiniteData, QueryClient } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversasDeExemplo, ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import type { ConversaResumo, PaginaConversas } from "@/lib/api/tipos";
import { COM_CPF, NOME_LEGIVEL } from "@/test/cpf-no-nome";
import { Lista } from "@/test/lista";
import { NA_TELA, ouvirAnuncios, renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";
import { BarraSuperior } from "./barra-superior";
import { ContextoDoShell } from "./contexto";

vi.mock("next/navigation", () => ({ useParams: () => ({}) }));
vi.mock("@/lib/api/cliente", async (original) => ({
  ...(await original<typeof import("@/lib/api/cliente")>()),
  irParaLogin: vi.fn(),
}));

/** Sem pausa entre as teclas: aqui são centenas, e cada pausa custa mais que a tecla. */
const usuario = userEvent.setup({ delay: null });
const NOME = "Tipos de ativo por contribuinte";
const FALHOU = "Não foi possível confirmar o novo nome.";
const LONGO = "O nome passou do limite de 120 caracteres.";

beforeEach(() => {
  vi.mocked(irParaLogin).mockClear();
  definirCsrf(CSRF_MOCK);
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(AGORA);
});

const campo = () => screen.getByRole<HTMLInputElement>("textbox", { name: "Nome da conversa" });
const botao = (name: string) => screen.getByRole("button", { name });
/** O texto da falha sob o campo. */
const falha = () => screen.findByText(FALHOU, NA_TELA);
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

/** A lista relida passa a trazer outra coisa. */
const relida = (queryClient: QueryClient, mudar: (conversas: ConversaResumo[]) => ConversaResumo[]) =>
  act(() =>
    queryClient.setQueryData<InfiniteData<PaginaConversas>>(
      chaves.lista(false),
      (lista) => lista && { ...lista, pages: lista.pages.map((p) => ({ ...p, itens: mudar(p.itens) })) },
    ),
  );

/** A conversa de exemplo vai para o grupo da data nova. Devolve o campo de lá, já com o foco. */
async function mudarDeGrupo(queryClient: QueryClient, grupo: "Hoje" | "Ontem") {
  const atualizada_em = new Date(AGORA.getTime() - (grupo === "Hoje" ? 0 : 24 * 3_600_000)).toISOString();
  relida(queryClient, (conversas) => conversas.map((c) => (c.id === ID_DEMO ? { ...c, atualizada_em } : c)));
  const deLa = () =>
    within(screen.getByRole("region", { name: grupo })).getByRole<HTMLInputElement>("textbox");
  await waitFor(() => expect(deLa()).toHaveFocus());
  return deLa();
}

async function pedirNome(nome: string) {
  await linkDe(nome);
  await usuario.click(screen.getByRole("button", { name: `Opções de ${nome}` }));
  await usuario.click(await screen.findByRole("menuitem", { name: "Renomear" }));
  await waitFor(() => expect(campo()).toHaveFocus());
}

async function abrirCampo(nome = NOME, filtro = "") {
  const tela = renderizar(<Lista filtro={filtro} />);
  await pedirNome(nome);
  return tela;
}

describe("renomear a conversa na lista", () => {
  it("abre o campo com o nome selecionado; Enter grava, e o foco vai para a conversa", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    const ouvidos = ouvirAnuncios();
    const { value, selectionStart, selectionEnd } = campo();
    expect([value, selectionStart, selectionEnd]).toEqual([NOME, 0, NOME.length]);

    await usuario.keyboard("  Ativos por titular {Enter}");
    expect(await linkDe("Ativos por titular")).toHaveFocus();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
    expect(ouvidos).toEqual(["Conversa renomeada."]);
  });

  it("funciona só com o teclado, e o Esc no menu devolve o foco ao botão de opções", async () => {
    renderizar(<Lista />);
    (await linkDe(NOME)).focus();
    await usuario.tab();
    const opcoes = screen.getByRole("button", { name: `Opções de ${NOME}` });
    expect(opcoes).toHaveFocus();
    await usuario.keyboard("{Enter}");
    expect(await screen.findByRole("menuitem", { name: "Renomear" })).toHaveFocus();
    await usuario.keyboard("{Escape}");
    await waitFor(() => expect(opcoes).toHaveFocus());

    await usuario.keyboard("{Enter}");
    await screen.findByRole("menu");
    await usuario.keyboard("{Enter}");
    await waitFor(() => expect(campo()).toHaveFocus());
  });

  it("a lista só muda com a resposta, e o nome que fica é o que a API devolveu", async () => {
    const soltar = segurar();
    const { container } = await abrirCampo();
    await usuario.keyboard("Dossiê 529.982.247-25{Enter}");
    await waitFor(() => expect(campo()).toHaveAttribute("readonly"));
    expect(campo()).toHaveAttribute("aria-busy", "true");
    await usuario.keyboard("{Escape}");
    expect(campo()).toHaveValue("Dossiê 529.982.247-25");

    soltar();
    expect(await linkDe("Dossiê [CPF]")).toHaveFocus();
    expect(container.innerHTML).not.toMatch(/529|cpf:/);
  });

  it("Enter e sair do campo, um logo depois do outro, são um pedido só", async () => {
    const pedidos = anotarPedidos();
    const soltar = segurar();
    await abrirCampo();
    await usuario.keyboard("Ativos por titular");
    // Na mesma tarefa: a tela ainda não foi desenhada com o pedido em curso.
    act(() => {
      campo().form!.requestSubmit();
      campo().form!.requestSubmit();
      campo().blur();
    });
    await waitFor(() => expect(pedidos).toHaveLength(1));
    act(() => campo().form!.requestSubmit());
    soltar();
    await linkDe("Ativos por titular");
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
  });

  it.each([
    ["fica com outras", () => true],
    ["fica vazio", (id: string) => id === ID_DEMO],
  ])(
    "a conversa muda de grupo no meio do nome, e o grupo de antes %s: a seleção vai junto, e nada é gravado",
    async (_, ficam) => {
      const pedidos = anotarPedidos();
      const { queryClient } = await abrirCampo();
      relida(queryClient, (conversas) => conversas.filter(({ id }) => ficam(id)));
      await waitFor(() => expect(screen.queryByText("Ontem") !== null).toBe(ficam("outra")));
      await usuario.keyboard("Ativos do titular");
      campo().setSelectionRange(7, 9, "backward");

      // De volta com a animação no meio, a conversa retoma a linha que estava saindo.
      for (const grupo of ["Ontem", "Hoje", "Ontem"] as const) {
        const { selectionStart, selectionEnd, selectionDirection } = await mudarDeGrupo(queryClient, grupo);
        expect([selectionStart, selectionEnd, selectionDirection]).toEqual([7, 9, "backward"]);
      }
      await usuario.keyboard("por");
      expect(campo()).toHaveValue("Ativos por titular");
      expect(pedidos).toEqual([]);

      await usuario.keyboard("{Enter}");
      // A lista relida a devolve para "Hoje", e o foco vai com ela.
      await waitFor(() => expect(screen.getByRole("link", { name: "Ativos por titular" })).toHaveFocus());
      expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
    },
  );

  it("a falha é dita uma vez por tentativa, por mais que a conversa mude de grupo, e o texto dela vai junto", async () => {
    servidor.use(recusar(500, "erro_interno"));
    const soltar = segurar();
    const { queryClient } = await abrirCampo();
    const ouvidos = ouvirAnuncios();
    await usuario.keyboard("Ativos por titular{Enter}");
    await waitFor(() => expect(campo()).toHaveAttribute("readonly"));
    await mudarDeGrupo(queryClient, "Ontem");
    await waitFor(() => expect(screen.getAllByRole("textbox")).toHaveLength(1));
    soltar();
    await falha();

    for (const grupo of ["Hoje", "Ontem"] as const) {
      await mudarDeGrupo(queryClient, grupo);
      await waitFor(() => expect(screen.getAllByRole("textbox")).toHaveLength(1));
      expect(campo()).toHaveValue("Ativos por titular");
      expect(campo()).toHaveAccessibleDescription(FALHOU);
    }
    expect(ouvidos).toEqual([FALHOU]);
    // Um alerta na linha falaria a cada vez que ela entra na página.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    await usuario.keyboard("{Enter}");
    await waitFor(() => expect(ouvidos).toEqual([FALHOU, FALHOU]));
  });

  it("a lista sai da tela com o pedido em curso: a que volta mostra o mesmo pedido, sem deixar fazer outro", async () => {
    const pedidos = anotarPedidos();
    const soltar = segurar();
    const { rerender } = await abrirCampo();
    await usuario.keyboard("Nome A{Enter}");
    await waitFor(() => expect(pedidos).toHaveLength(1));

    rerender(<></>);
    rerender(<Lista />);
    expect(campo()).toHaveValue("Nome A");
    expect(campo()).toHaveAttribute("readonly");
    expect(campo()).not.toHaveFocus();
    await usuario.type(campo(), "Nome B{Enter}{Escape}");
    expect(campo()).toHaveValue("Nome A");

    soltar();
    await linkDe("Nome A");
    await pedirNome("Nome A");
    await usuario.keyboard("Nome B{Enter}");
    await linkDe("Nome B");
    expect(pedidos).toEqual([{ titulo: "Nome A" }, { titulo: "Nome B" }]);
  });

  it("a lista sai da tela e o pedido falha: a que volta mostra o texto e o aviso, sem pedir de novo", async () => {
    const pedidos = anotarPedidos();
    const { rerender } = await abrirCampo();
    const ouvidos = ouvirAnuncios();
    servidor.use(recusar(503, "indisponivel"));
    await usuario.keyboard("Ativos por titular");
    act(() => campo().blur());
    rerender(<></>);
    await waitFor(() => expect(ouvidos).toEqual([FALHOU]));

    rerender(<Lista />);
    expect(campo()).toHaveValue("Ativos por titular");
    expect(campo()).toHaveAccessibleDescription(FALHOU);
    expect(pedidos).toHaveLength(1);
    expect(ouvidos).toEqual([FALHOU]);

    servidor.resetHandlers();
    await usuario.click(botao("Tentar de novo"));
    await linkDe("Ativos por titular");
    expect(pedidos).toHaveLength(2);
  });

  it("o botão que abre a lista diz que há um nome sem confirmação, até ele ser gravado ou largado", async () => {
    const tela = (lista: ReactElement | null) => (
      <ContextoDoShell
        value={{ lateralAberta: false, alternarLateral: vi.fn(), abrirMenu: vi.fn(), depoisDoMenu: vi.fn() }}
      >
        <BarraSuperior />
        {lista}
      </ContextoDoShell>
    );
    const comLista = tela(<Lista />);
    const SEM_SINAL = ["Abrir menu", "Abrir barra lateral"];
    const COM_SINAL = SEM_SINAL.map((nome) => `${nome}: há um nome sem confirmação`);
    const nomes = () =>
      screen.getAllByRole("button", { name: /^Abrir/ }).map((b) => b.getAttribute("aria-label"));

    servidor.use(recusar(503, "indisponivel"));
    const { rerender } = renderizar(comLista);
    await linkDe(NOME);
    await pedirNome(NOME);
    await usuario.keyboard("Ativos por titular");
    expect(nomes()).toEqual(SEM_SINAL);
    await usuario.keyboard("{Enter}");
    await falha();
    // Com a lista fora da tela, o sinal é o que resta.
    rerender(tela(null));
    expect(nomes()).toEqual(COM_SINAL);
    rerender(comLista);
    await usuario.click(botao("Desistir"));
    expect(nomes()).toEqual(SEM_SINAL);
  });

  it("a releitura da lista também falha: a lista, o texto e o aviso ficam, e a volta da rede não reenvia", async () => {
    const pedidos = anotarPedidos();
    const { queryClient } = await abrirCampo();
    const semRede = () => HttpResponse.error();
    servidor.use(http.patch("*/v1/conversas/:id", semRede), http.get("*/v1/conversas", semRede));
    await usuario.keyboard("Ativos por titular{Enter}");
    await falha();
    await waitFor(() => expect(queryClient.getQueryState(chaves.lista(false))?.status).toBe("error"));
    const conferir = () => {
      expect(campo()).toHaveValue("Ativos por titular");
      expect(campo()).toHaveAccessibleDescription(FALHOU);
      expect(screen.getByRole("link", { name: "Cálculo do imposto devido" })).toBeInTheDocument();
    };
    conferir();

    servidor.resetHandlers();
    await act(() => queryClient.refetchQueries({ queryKey: chaves.lista(false) }));
    conferir();
    expect(pedidos).toHaveLength(1);
  });

  it("o nome como foi escrito fica só no campo e no pedido", async () => {
    const DIGITADO = "Dossiê 529.982.247-25";
    // Os 11 algarismos, nas duas grafias: só os três primeiros aparecem por acaso em um id ou pseudônimo.
    const DIGITADO_NO_CACHE = /Dossiê \d|529\.?982\.?247-?25/;
    const { container, queryClient } = await abrirCampo();
    // Sem os pseudônimos do mock: em um deles, os mesmos algarismos podem aparecer por acaso.
    const guardado = () =>
      JSON.stringify(
        [...queryClient.getMutationCache().getAll(), ...queryClient.getQueryCache().getAll()].map(
          ({ state }) => state,
        ),
      ).replace(/<cpf:[0-9a-f]{64}>/g, "[CPF]");
    servidor.use(recusar(500, "erro_interno"));
    await usuario.keyboard(DIGITADO);
    expect(guardado()).not.toMatch(DIGITADO_NO_CACHE);
    await usuario.keyboard("{Enter}");
    expect(guardado()).not.toMatch(DIGITADO_NO_CACHE);
    await falha();
    expect(guardado()).not.toMatch(DIGITADO_NO_CACHE);
    await usuario.keyboard("{Escape}");
    await linkDe(NOME);
    expect(guardado() + container.innerHTML).not.toMatch(DIGITADO_NO_CACHE);

    servidor.resetHandlers();
    const soltar = segurar();
    await pedirNome(NOME);
    await usuario.keyboard(`${DIGITADO}{Enter}`);
    await waitFor(() => expect(campo()).toHaveAttribute("readonly"));
    expect(guardado()).not.toMatch(DIGITADO_NO_CACHE);
    soltar();
    await linkDe("Dossiê [CPF]");
    expect(guardado() + container.innerHTML).not.toMatch(DIGITADO_NO_CACHE);
  });

  it("acima do teto da API, avisa e não envia nem corta; caracteres são contados como na API", async () => {
    const pedidos = anotarPedidos();
    const nome = "😀".repeat(121);
    await abrirCampo();
    await usuario.paste(`  ${nome}  `);
    expect(campo()).toHaveValue(`  ${nome}  `);
    expect(screen.getByText("Ele tem 121.")).toBeInTheDocument();
    expect(campo()).toHaveAccessibleDescription(LONGO);
    expect(screen.queryByRole("button", { name: "Tentar de novo" })).not.toBeInTheDocument();
    await usuario.keyboard("{Enter}");
    await usuario.tab();
    expect(campo()).toHaveValue(`  ${nome}  `);
    expect(pedidos).toEqual([]);

    await usuario.clear(campo());
    await usuario.paste("😀".repeat(120));
    expect(screen.queryByText(LONGO, NA_TELA)).not.toBeInTheDocument();
    expect(campo()).toBeValid();
    await usuario.keyboard("{Enter}");
    await linkDe("😀".repeat(120));
    expect(pedidos).toEqual([{ titulo: "😀".repeat(120) }]);
  });

  it("o limite é dito quando o nome passa dele e a cada tentativa de gravar, e não a cada tecla", async () => {
    const { queryClient } = await abrirCampo();
    const ouvidos = ouvirAnuncios();
    await usuario.paste("a".repeat(120));
    expect(ouvidos).toEqual([]);
    await usuario.keyboard("bcd");
    await mudarDeGrupo(queryClient, "Ontem");
    expect(ouvidos).toEqual([LONGO]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByRole("textbox")).toHaveLength(1));
    await usuario.keyboard("{Backspace}{Backspace}{Backspace}e");
    expect(ouvidos).toEqual([LONGO, LONGO]);
    // Quem tenta gravar assim mesmo ouve por que o nome não foi.
    await usuario.keyboard("{Enter}");
    expect(ouvidos).toEqual([LONGO, LONGO, LONGO]);
  });

  describe("o nome que a API já tem acima do teto", () => {
    // Até o #288, ela trocava cada ligadura ("ﬁ") por duas letras depois de contar.
    const COMPRIDO = "fi".repeat(61);

    async function abrirComprido() {
      const pedidos = anotarPedidos();
      const itens = conversasDeExemplo(AGORA).map((c) => (c.id === ID_DEMO ? { ...c, titulo: COMPRIDO } : c));
      servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
      await abrirCampo(COMPRIDO);
      return { pedidos, ouvidos: ouvirAnuncios() };
    }

    it.each([
      ["Enter", () => usuario.keyboard("{Enter}")],
      ["Tab", () => usuario.tab()],
    ])("não prende quem não mexeu nele: %s encerra a edição, sem pedido nem aviso", async (_, sair) => {
      const { pedidos, ouvidos } = await abrirComprido();
      expect(campo()).toHaveValue(COMPRIDO);
      expect(campo()).toBeValid();
      expect(campo()).not.toHaveAccessibleDescription();
      await sair();
      expect(await linkDe(COMPRIDO)).toBeInTheDocument();
      expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
      expect(pedidos).toEqual([]);
      expect(ouvidos).toEqual([]);
    });

    it("mexido e ainda acima, espera a pessoa; de volta ao que era, encerra", async () => {
      const { pedidos, ouvidos } = await abrirComprido();
      await usuario.type(campo(), "!");
      expect(campo()).toBeInvalid();
      expect(campo()).toHaveAccessibleDescription(LONGO);
      expect(ouvidos).toEqual([LONGO]);
      await usuario.keyboard("{Enter}");
      await usuario.tab();
      expect(campo()).toHaveValue(`${COMPRIDO}!`);
      expect(ouvidos).toEqual([LONGO, LONGO, LONGO]);

      await usuario.type(campo(), "{Backspace}");
      expect(campo()).toBeValid();
      await usuario.keyboard("{Enter}");
      expect(await linkDe(COMPRIDO)).toHaveFocus();
      expect(pedidos).toEqual([]);
      expect(ouvidos).toHaveLength(3);
    });
  });

  it("a conversa que não existe mais sai da lista, e o campo sai com ela", async () => {
    await abrirCampo();
    const ouvidos = ouvirAnuncios();
    const restantes = conversasDeExemplo(AGORA).filter((c) => c.titulo !== NOME && !c.arquivada);
    servidor.use(
      recusar(404, "conversa_nao_encontrada"),
      http.get("*/v1/conversas", () => HttpResponse.json({ itens: restantes, proximo_cursor: null })),
    );
    await usuario.keyboard("Ativos por titular{Enter}");
    await waitFor(() => expect(screen.queryByRole("textbox")).not.toBeInTheDocument());
    await waitFor(() => expect(screen.queryByRole("link", { name: NOME })).not.toBeInTheDocument());
    expect(ouvidos).toEqual([FALHOU]);
  });

  it.each(COM_CPF)(
    "o CPF %s aparece no campo como na lista, e sem mudança nada é gravado",
    async (_, titulo) => {
      const itens = [{ ...conversasDeExemplo(AGORA)[0]!, titulo }];
      servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
      const pedidos = anotarPedidos();
      await abrirCampo(NOME_LEGIVEL);
      expect(campo()).toHaveValue(NOME_LEGIVEL);
      await usuario.keyboard("{End} de 2026{Backspace>8/}{Enter}");
      expect(await linkDe(NOME_LEGIVEL)).toHaveFocus();
      expect(pedidos).toEqual([]);
    },
  );

  it.each(COM_CPF)(
    "o nome com um CPF %s que chega com o campo aberto, escrito como se lê, não é gravado",
    async (_, titulo) => {
      const pedidos = anotarPedidos();
      const { queryClient } = await abrirCampo();
      relida(queryClient, (conversas) => conversas.map((c) => (c.id === ID_DEMO ? { ...c, titulo } : c)));
      await usuario.paste(NOME_LEGIVEL);
      await usuario.keyboard("{Enter}");
      expect(await linkDe(NOME_LEGIVEL)).toHaveFocus();
      expect(pedidos).toEqual([]);
    },
  );

  it("Esc desiste, sem pedido, e o foco volta à conversa", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await usuario.keyboard("Outro nome");
    // O Esc que só cancela a composição de um acento não é desistir.
    fireEvent.keyDown(campo(), { key: "Escape", isComposing: true });
    expect(campo()).toHaveValue("Outro nome");
    await usuario.keyboard("{Escape}");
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
    await usuario.keyboard(`${texto}{Enter}`);
    expect(await linkDe(NOME)).toHaveFocus();
    expect(pedidos).toEqual([]);
  });

  it("sair do campo grava, e o foco fica onde a pessoa o pôs", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await usuario.keyboard("Ativos por titular");
    await usuario.tab();
    const seguinte = screen.getByRole("link", { name: "Cálculo do imposto devido" });
    expect(seguinte).toHaveFocus();
    await linkDe("Ativos por titular");
    expect(seguinte).toHaveFocus();
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
  });

  it("trocar de janela não grava: o campo espera a volta", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await usuario.keyboard("Ativos por");
    // O blur da janela chega ao campo, que continua sendo o elemento ativo da página.
    fireEvent.blur(campo());
    await usuario.keyboard(" titular{Enter}");
    await linkDe("Ativos por titular");
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }]);
  });

  it("o campo que some da tela, com a janela que mudou de largura, não grava: o texto espera a pessoa", async () => {
    const pedidos = anotarPedidos();
    await abrirCampo();
    await usuario.keyboard("Ativos por");
    // O jsdom não tem `checkVisibility`. No navegador, o foco sai antes de a barra ficar inerte.
    campo().checkVisibility = () => false;
    act(() => campo().blur());
    expect(campo()).not.toHaveFocus();
    expect(campo()).toHaveValue("Ativos por");
    expect(campo()).not.toHaveAttribute("readonly");
    campo().checkVisibility = () => true;
    act(() => campo().focus());
    await usuario.tab();
    await linkDe("Ativos por");
    expect(pedidos).toEqual([{ titulo: "Ativos por" }]);
  });

  it("a falha aparece sob o campo, com o texto de pé; sair não repete o pedido, e Enter repete", async () => {
    const pedidos = anotarPedidos();
    servidor.use(recusar(500, "erro_interno"));
    await abrirCampo();
    await usuario.keyboard("Ativos por titular{Enter}");
    await falha();
    expect(campo()).toHaveFocus();
    expect(campo()).toHaveAccessibleDescription(FALHOU);
    expect(campo()).toBeInvalid();

    await usuario.tab();
    await usuario.click(campo());
    expect(campo()).toHaveValue("Ativos por titular");
    expect(pedidos).toHaveLength(1);

    servidor.resetHandlers();
    await usuario.keyboard("{Enter}");
    await linkDe("Ativos por titular");
    expect(pedidos).toHaveLength(2);
  });

  it("pelos botões da falha: tentar de novo continua no campo, e desistir volta à conversa", async () => {
    const pedidos = anotarPedidos();
    servidor.use(recusar(500, "erro_interno"));
    await abrirCampo();
    await usuario.keyboard("Ativos por titular{Enter}");
    await falha();
    await usuario.tab();
    expect(botao("Tentar de novo")).toHaveFocus();
    await usuario.keyboard("{Enter}");
    expect(campo()).toHaveFocus();
    await waitFor(() => expect(pedidos).toHaveLength(2));
    await falha();

    await usuario.tab();
    await usuario.tab();
    expect(botao("Desistir")).toHaveFocus();
    await usuario.keyboard("{Enter}");
    expect(await linkDe(NOME)).toHaveFocus();
    expect(pedidos).toHaveLength(2);
  });

  it.each([
    ["pelo botão", () => usuario.click(botao("Desistir"))],
    ["com Esc, depois de escrever outro", () => usuario.type(campo(), " e CPF{Escape}")],
    ["com o campo vazio", () => usuario.type(campo(), "{Control>}a{/Control}{Backspace}{Enter}")],
  ])("desistir %s do nome sem confirmação relê a lista: o pedido pode ter valido", async (_, desistir) => {
    const { queryClient } = await abrirCampo();
    const lida = queryClient.getQueryData(chaves.lista(false));
    // A API grava, e nem a resposta nem a releitura chegam.
    const semRede = () => HttpResponse.error();
    servidor.use(http.patch("*/v1/conversas/:id", semRede), http.get("*/v1/conversas", semRede));
    await usuario.keyboard("Ativos por titular{Enter}");
    await falha();
    await waitFor(() => expect(queryClient.getQueryState(chaves.lista(false))?.status).toBe("error"));
    const [pagina] = (lida as { pages: PaginaConversas[] }).pages;
    const itens = pagina!.itens.map((c) => (c.titulo === NOME ? { ...c, titulo: "Ativos por titular" } : c));
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ ...pagina, itens })));

    await desistir();
    expect(await linkDe("Ativos por titular")).toBeInTheDocument();
  });

  it("tentar de novo pelo mouse não abre o teclado do celular, nem puxa o foco de quem foi para outro lugar", async () => {
    servidor.use(recusar(500, "erro_interno"));
    renderizar(
      <>
        <Lista />
        <input aria-label="Pergunta" />
      </>,
    );
    await linkDe(NOME);
    await pedirNome(NOME);
    await usuario.keyboard("Ativos por titular{Enter}");
    await falha();
    servidor.resetHandlers();
    const soltar = segurar();
    await usuario.click(botao("Tentar de novo"));
    await waitFor(() => expect(campo()).toHaveAttribute("readonly"));
    expect(campo()).not.toHaveFocus();
    const pergunta = screen.getByRole("textbox", { name: "Pergunta" });
    await usuario.click(pergunta);
    soltar();
    await linkDe("Ativos por titular");
    expect(pergunta).toHaveFocus();
  });

  it("escrever de novo tira o aviso da falha", async () => {
    servidor.use(recusar(500, "erro_interno"));
    await abrirCampo();
    await usuario.keyboard("Ativos{Enter}");
    await falha();
    await usuario.keyboard(" por titular");
    expect(screen.queryByText(FALHOU, NA_TELA)).not.toBeInTheDocument();
    expect(campo()).toBeValid();
  });

  it("sessão vencida leva ao login", async () => {
    servidor.use(recusar(401, "sessao_necessaria"));
    await abrirCampo();
    await usuario.keyboard("Ativos{Enter}");
    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("o título que chega com o campo aberto não apaga o texto, e confirmar sem mudar nada não o troca", async () => {
    const pedidos = anotarPedidos();
    let titulo = "Quais tipos de ativo existem";
    const [primeira, segunda] = conversasDeExemplo(AGORA);
    // Com o campo aberto, o título novo não aparece na linha dele: quem mostra que a lista mudou é a outra.
    const pagina = (): PaginaConversas => ({
      itens: [
        { ...primeira!, titulo, titulo_origem: "provisorio" },
        { ...segunda!, titulo: `Depois de ${titulo}` },
      ],
      proximo_cursor: null,
    });
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json(pagina())));
    const { queryClient } = await abrirCampo(titulo);
    async function chegar(novo: string) {
      titulo = novo;
      await act(() => queryClient.refetchQueries({ queryKey: chaves.lista(false) }));
      await linkDe(`Depois de ${novo}`);
    }
    await usuario.keyboard("Rascunho");

    await chegar("Tipos de ativo");
    expect(campo()).toHaveValue("Rascunho");
    await usuario.clear(campo());
    await usuario.keyboard("Quais tipos de ativo existem{Enter}");
    expect(await linkDe("Tipos de ativo")).toHaveFocus();
    // Nem com o nome que a lista já mostra há o que gravar.
    await pedirNome("Tipos de ativo");
    await chegar("Tipos de ativo e titulares");
    await usuario.keyboard("Tipos de ativo e titulares{Enter}");
    expect(await linkDe("Tipos de ativo e titulares")).toHaveFocus();
    expect(pedidos).toEqual([]);
  });

  it("depois de um pedido sem confirmação, voltar ao nome de antes também é gravado", async () => {
    const pedidos = anotarPedidos();
    servidor.use(recusar(504, "tempo_esgotado"));
    await abrirCampo();
    await usuario.keyboard("Ativos por titular{Enter}");
    await falha();
    servidor.resetHandlers();
    await usuario.clear(campo());
    await usuario.keyboard(`${NOME}{Enter}`);
    expect(await linkDe(NOME)).toHaveFocus();
    expect(pedidos).toEqual([{ titulo: "Ativos por titular" }, { titulo: NOME }]);
  });

  it("o que foi renomeado numa busca segue nela até ela mudar, mesmo sem o termo", async () => {
    const nomes = () => screen.getAllByRole("link").map((link) => link.textContent);
    const { rerender } = await abrirCampo("Documentos exigidos para imóvel", "imóvel");
    await usuario.keyboard("Papéis da casa{Enter}");
    expect(await linkDe("Papéis da casa")).toHaveFocus();
    await pedirNome("Ganho de capital na alienação de imóvel");
    await usuario.keyboard("Venda da casa{Enter}");
    await linkDe("Venda da casa");
    expect(nomes()).toEqual(["Papéis da casa", "Venda da casa"]);

    const buscar = (filtro: string) => rerender(<Lista filtro={filtro} />);
    buscar("dossiê");
    expect(nomes()).toEqual(["Pendências do dossiê CT-001", "Ranking de complexidade dos dossiês"]);
    // A mesma busca, feita de novo, é outra: vale só o que os nomes têm agora.
    buscar("imóvel");
    expect(screen.getByText("Nenhuma conversa com esse título.")).toBeInTheDocument();
    buscar("da casa");
    expect(nomes()).toEqual(["Papéis da casa", "Venda da casa"]);
  });

  it("o nome em edição fica à vista em qualquer busca, e a conversa também, depois de gravado", async () => {
    servidor.use(recusar(503, "indisponivel"));
    const { rerender } = await abrirCampo();
    await usuario.keyboard("Ativos por titular{Enter}");
    await falha();

    rerender(<Lista filtro="não existe" />);
    expect(campo()).toHaveValue("Ativos por titular");
    expect(campo()).toHaveAccessibleDescription(FALHOU);
    expect(screen.queryAllByRole("link")).toEqual([]);

    servidor.resetHandlers();
    await usuario.type(campo(), "{Enter}");
    expect(await linkDe("Ativos por titular")).toHaveFocus();
    rerender(<Lista filtro="nada" />);
    expect(screen.getByText("Nenhuma conversa com esse título.")).toBeInTheDocument();
  });

  it("com a lista na barra e na gaveta, o foco volta para a que a pessoa usou", async () => {
    renderizar(
      <>
        <section aria-label="Barra">
          <Lista />
        </section>
        <section aria-label="Gaveta">
          <Lista />
        </section>
      </>,
    );
    const em = (lugar: string) => within(screen.getByRole("region", { name: lugar }));
    async function renomearEm(lugar: string, de: string, para: string) {
      await usuario.click(await em(lugar).findByRole("button", { name: `Opções de ${de}` }));
      await usuario.click(await screen.findByRole("menuitem", { name: "Renomear" }));
      const nome = em(lugar).getByRole("textbox", { name: "Nome da conversa" });
      await waitFor(() => expect(nome).toHaveFocus());
      await usuario.keyboard(`${para}{Enter}`);
      expect(await em(lugar).findByRole("link", { name: para })).toHaveFocus();
    }
    await renomearEm("Gaveta", NOME, "Nome A");
    await renomearEm("Barra", "Nome A", "Nome B");
    await renomearEm("Gaveta", "Nome B", "Nome C");
  });

  it("o nome de antes não passa pela tela entre o campo e o nome novo", async () => {
    const soltar = segurar();
    const { container } = await abrirCampo();
    await usuario.keyboard("Ativos por titular{Enter}");
    await waitFor(() => expect(campo()).toHaveAttribute("readonly"));
    const vistos: string[] = [];
    const observador = new MutationObserver(() =>
      vistos.push(...[...container.querySelectorAll("a")].map((link) => link.textContent)),
    );
    observador.observe(container, { childList: true, subtree: true, characterData: true });
    soltar();
    await linkDe("Ativos por titular");
    observador.disconnect();
    expect(vistos).toContain("Ativos por titular");
    expect(vistos).not.toContain(NOME);
  });
});
