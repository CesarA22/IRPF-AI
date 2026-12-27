import { expect, test, type Page } from "@playwright/test";
import { conversasDeExemplo, ID_DEMO } from "../mocks/dados.ts";
import { AGORA } from "../playwright.config.ts";
import { TOQUE_DUPLO_MS } from "../src/lib/toque-duplo.ts";
import {
  abrirConversa,
  abrirMenuSobre,
  caixaDe,
  comAnel,
  entrar,
  porOndePassa,
  quemDiz,
  segurarRespostas,
  semPrazoNosAvisos,
  usarPonteiro,
  violacoes,
} from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const VIZINHA = "Cálculo do imposto devido";
const ANTIGA = "Carnê-leão de aluguéis";
/** Mais abaixo na lista: o menu dela alcança os avisos. */
const DE_BAIXO = "Ganho de capital na alienação de imóvel";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas", exact: true });
const arquivadas = (page: Page) => page.getByRole("navigation", { name: "Conversas arquivadas" });
/** O aviso desta conversa, com o que ele diz dela. */
const aviso = (page: Page, nome = NOME, texto = "Conversa arquivada.") =>
  page.getByRole("group", { name: `${texto} ${nome}` });
const marca = (page: Page) => page.getByRole("banner").getByText("Arquivada", { exact: true });
const abrirArquivadas = (page: Page) => page.getByRole("button", { name: "Arquivadas", exact: true });

/** Pelo mouse, no menu de uma conversa. */
async function escolher(page: Page, nome: string, acao: string) {
  await page.getByRole("link", { name: nome }).hover();
  await page.getByRole("button", { name: `Opções de ${nome}` }).click();
  await page.getByRole("menuitem", { name: acao, exact: true }).click();
}

/** Pelo teclado, a partir da conversa na lista. */
async function arquivarPeloTeclado(page: Page) {
  await lista(page).getByRole("link", { name: NOME }).focus();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("menuitem", { name: "Arquivar" })).toBeFocused();
  await page.keyboard.press("Enter");
}

test.describe("arquivar a conversa", () => {
  test("pelo teclado: o foco vai para o aviso, e desfazer a devolve com ele", async ({ page }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    const link = lista(page).getByRole("link", { name: NOME });
    await arquivarPeloTeclado(page);
    await expect(aviso(page)).toBeFocused();
    expect(await aviso(page).evaluate(comAnel)).toBe(true);
    await expect(link).toHaveCount(0);
    await expect(marca(page)).toBeVisible();
    expect(await violacoes(page)).toEqual([]);

    await page.keyboard.press("Tab");
    await expect(aviso(page).getByRole("button", { name: "Desfazer" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(link).toBeFocused();
    await expect(aviso(page)).toHaveCount(0);
    await expect(marca(page)).toHaveCount(0);
  });

  test("pelo mouse, e de volta pela lista das arquivadas, também depois de recarregar", async ({ page }) => {
    await entrar(page);
    await page.reload();
    await escolher(page, NOME, "Arquivar");
    await expect(aviso(page)).toBeVisible();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    // O foco está na lista, e só o teclado vê o anel dele.
    await expect(lista(page)).toBeFocused();
    expect(await lista(page).evaluate(comAnel)).toBe(false);

    await page.reload();
    await expect(lista(page).getByRole("link", { name: VIZINHA })).toBeVisible();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await abrirArquivadas(page).click();
    await expect(arquivadas(page)).toBeFocused();
    await expect(arquivadas(page).getByRole("link")).toHaveText([NOME, ANTIGA, /^Conferência/]);
    expect(await violacoes(page)).toEqual([]);

    await arquivadas(page).getByRole("link", { name: NOME }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(NOME);
    await expect(marca(page)).toBeVisible();
    await escolher(page, NOME, "Desarquivar");
    await expect(aviso(page, NOME, "Conversa desarquivada.")).toBeVisible();
    await expect(arquivadas(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await expect(marca(page)).toHaveCount(0);

    await page.getByRole("button", { name: "Voltar para as conversas" }).click();
    await expect(abrirArquivadas(page)).toBeFocused();
    const deHoje = lista(page).getByRole("region", { name: "Hoje" }).getByRole("link");
    await expect(deHoje.first()).toHaveText(NOME);
    // Desfeito daqui, ela sai desta lista, e o foco não sai com ela.
    await page.getByRole("button", { name: "Desfazer" }).click();
    await expect(lista(page)).toBeFocused();
    await expect(deHoje).toHaveText([VIZINHA, /^Pendências/]);
  });

  test("a página e a lista lidas antes, que chegam depois, não a mostram como era", async ({ page }) => {
    await entrar(page);
    // A API já respondeu aos dois pedidos. Só a entrega ao navegador atrasa.
    const pagina = await segurarRespostas(page, (url) => url.pathname === `/conversas/${ID_DEMO}`);
    await lista(page).getByRole("link", { name: NOME }).click();
    await pagina.lida;
    const releitura = await segurarRespostas(page, (url) => url.pathname === "/api/v1/conversas");
    // Arquivar outra conversa pede a releitura da lista.
    await escolher(page, VIZINHA, "Arquivar");
    await expect(aviso(page, VIZINHA)).toBeVisible();
    await releitura.lida;

    await escolher(page, NOME, "Arquivar");
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    const entregue = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/conversas");
    pagina.soltar();
    releitura.soltar();
    expect(await (await entregue).text()).toContain(ID_DEMO);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(NOME);
    await expect(marca(page)).toBeVisible();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
  });

  test("duas ao mesmo tempo: a que demora não move o aviso da outra debaixo do ponteiro", async ({
    page,
  }) => {
    await entrar(page);
    const api = await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${ID_DEMO}`);
    await escolher(page, NOME, "Arquivar");
    await api.lida;
    await escolher(page, VIZINHA, "Arquivar");
    const desfazer = (nome: string) => aviso(page, nome).getByRole("button", { name: "Desfazer" });
    await desfazer(VIZINHA).hover();
    const antes = await desfazer(VIZINHA).boundingBox();
    api.soltar();
    await expect(aviso(page)).toBeVisible();
    expect(await desfazer(VIZINHA).boundingBox()).toEqual(antes);
    await desfazer(VIZINHA).click();
    await expect(lista(page).getByRole("link", { name: VIZINHA })).toBeFocused();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await desfazer(NOME).click();
    await expect(lista(page).getByRole("link", { name: NOME })).toBeFocused();
  });

  test("com a pilha no limite dela, os que chegam não movem o que está sob o ponteiro", async ({ page }) => {
    await semPrazoNosAvisos(page);
    await page.setViewportSize({ width: 1366, height: 560 });
    await entrar(page);
    const [demorada, outra] = ["Pendências do dossiê CT-001", "Documentos exigidos para imóvel"] as const;
    const idDa = (nome: string) => conversasDeExemplo(new Date(AGORA)).find((c) => c.titulo === nome)!.id;
    const presas = [];
    for (const nome of [demorada, outra]) {
      presas.push(await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${idDa(nome)}`));
      await escolher(page, nome, "Arquivar");
      await presas.at(-1)!.lida;
    }
    for (const nome of [NOME, VIZINHA]) {
      await escolher(page, nome, "Arquivar");
      await expect(aviso(page, nome)).toBeVisible();
    }
    const alvo = aviso(page, NOME).getByRole("button", { name: "Desfazer" });
    await alvo.hover();
    const lugares = await porOndePassa(alvo);
    for (const [n, nome] of [demorada, outra].entries()) {
      presas[n]!.soltar();
      await expect(aviso(page, nome)).toBeAttached();
    }
    const pilha = aviso(page, NOME).locator("../..");
    expect(await pilha.evaluate((no) => no.scrollHeight - no.clientHeight)).toBeGreaterThan(72);
    expect(await lugares()).toHaveLength(1);
    await page.mouse.down();
    await page.mouse.up();
    await expect(lista(page).getByRole("link", { name: NOME })).toBeFocused();
  });

  test("o menu da própria linha está aberto quando a resposta chega: o foco vai para o aviso", async ({
    page,
  }) => {
    await entrar(page);
    const api = await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${ID_DEMO}`);
    await arquivarPeloTeclado(page);
    await api.lida;
    await expect(page.getByRole("button", { name: `Opções de ${NOME}` })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
    api.soltar();
    await expect(aviso(page)).toBeFocused();
    await expect(page.getByRole("menu")).toHaveCount(0);
    // O menu que fecha devolve o foco a quem o abriu, e a linha dele já saiu.
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await expect(aviso(page)).toBeFocused();
  });
});

test.describe("a janela muda de largura", () => {
  test.use({ viewport: { width: 800, height: 800 } });
  const DESKTOP = { width: 1330, height: 800 };
  const abrirMenu = (page: Page) => page.getByRole("button", { name: "Abrir menu" }).click();

  /** Arquiva pelo menu, e a janela alarga antes de a resposta chegar. */
  async function alargarComOPedidoNoAr(page: Page, arquivar: () => Promise<void>) {
    const api = await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${ID_DEMO}`);
    await abrirMenu(page);
    await arquivar();
    await api.lida;
    await page.setViewportSize(DESKTOP);
    await expect(page.getByRole("dialog", { name: "Menu" })).toHaveCount(0);
    const linha = lista(page).getByRole("listitem").filter({ hasText: NOME });
    await expect(linha).toHaveAttribute("aria-busy", "true");
    api.soltar();
    await expect(aviso(page).getByRole("button", { name: "Desfazer" })).toBeInViewport({ ratio: 1 });
    await expect(linha).toHaveCount(0);
  }

  test("com o pedido no ar: um aviso só, dito uma vez, com o desfazer na barra", async ({ page }) => {
    await entrar(page);
    const ditaPor = await quemDiz(page, "Conversa arquivada.");
    await alargarComOPedidoNoAr(page, () => escolher(page, NOME, "Arquivar"));
    expect(await ditaPor()).toEqual(["status"]);
  });

  test("com o pedido no ar, pelo teclado: o foco que o menu levou vai para o aviso", async ({ page }) => {
    await entrar(page);
    await alargarComOPedidoNoAr(page, () => arquivarPeloTeclado(page));
    await expect(aviso(page)).toBeFocused();
  });
});

for (const { onde, uso } of [
  { onde: "no computador", uso: { viewport: { width: 1366, height: 700 } } },
  { onde: "no celular", uso: { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true } },
]) {
  test.describe(`o Desfazer entra debaixo do Arquivar, ${onde}`, () => {
    test.use(uso);

    test("o segundo de um clique duplo não desfaz, e meio segundo depois o mesmo ponto desfaz", async ({
      page,
      hasTouch,
    }) => {
      const pedidos: string[] = [];
      page.on("request", (pedido) => {
        if (pedido.method() === "PATCH") pedidos.push(pedido.postData()!);
      });
      await semPrazoNosAvisos(page);
      await entrar(page);
      if (hasTouch) await page.getByRole("button", { name: "Abrir menu" }).tap();
      const desfazer = (nome: string) => aviso(page, nome).getByRole("button", { name: "Desfazer" });
      // Onde o desfazer aparece.
      await page.getByRole("button", { name: `Opções de ${NOME}` }).click();
      await page.getByRole("menuitem", { name: "Arquivar", exact: true }).click();
      const alvo = await caixaDe(desfazer(NOME));
      await desfazer(NOME).press("Enter");
      await expect(aviso(page)).toHaveCount(0);
      pedidos.length = 0;

      const ponto = await abrirMenuSobre(page, DE_BAIXO, "Arquivar", alvo);
      const ponteiro = await usarPonteiro(page, hasTouch ? "touch" : "mouse");
      const primeiro = Date.now();
      await ponteiro.clicar(ponto, primeiro);
      await expect(desfazer(DE_BAIXO)).toBeVisible();
      await ponteiro.clicar(ponto, primeiro + 330);
      // Se este desfizesse, o botão já diria "Desfazendo…".
      await expect(desfazer(DE_BAIXO)).toBeVisible();
      await ponteiro.clicar(ponto, primeiro + 2 * TOQUE_DUPLO_MS);
      await expect(lista(page).getByRole("link", { name: DE_BAIXO })).toBeVisible();
      expect(pedidos).toEqual(['{"arquivada":true}', '{"arquivada":false}']);
    });
  });
}

test.describe("no celular", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("arquivar, desfazer e desarquivar com o dedo, sem sair do menu", async ({ page }) => {
    await semPrazoNosAvisos(page);
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    const escolherComODedo = async (nome: string, acao: string) => {
      await page.getByRole("button", { name: `Opções de ${nome}` }).tap();
      const item = page.getByRole("menuitem", { name: acao, exact: true });
      expect((await caixaDe(item)).height).toBeGreaterThanOrEqual(40);
      await item.tap();
    };
    await escolherComODedo(NOME, "Arquivar");
    const desfazer = aviso(page).getByRole("button", { name: "Desfazer" });
    await expect(desfazer).toBeInViewport({ ratio: 1 });
    expect((await caixaDe(desfazer)).height).toBeGreaterThanOrEqual(40);
    await desfazer.tap();
    await expect(lista(page).getByRole("link", { name: NOME })).toBeInViewport({ ratio: 1 });

    await abrirArquivadas(page).tap();
    await escolherComODedo(ANTIGA, "Desarquivar");
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toHaveCount(0);
    await expect(aviso(page, ANTIGA, "Conversa desarquivada.")).toBeInViewport({ ratio: 1 });
    expect(await violacoes(page)).toEqual([]);
    await abrirArquivadas(page).tap();
    await expect(lista(page).getByRole("link", { name: ANTIGA })).toBeAttached();
  });
});
