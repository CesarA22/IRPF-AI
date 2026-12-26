import { expect, test, type Page } from "@playwright/test";
import { entrar, porOndePassa, semPrazoNosAvisos, violacoes } from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const ANTIGA = "Carnê-leão de aluguéis";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas", exact: true });
const arquivadas = (page: Page) => page.getByRole("navigation", { name: "Conversas arquivadas" });
const botao = (page: Page) => page.getByRole("button", { name: "Arquivadas", exact: true });
const sair = (page: Page) => page.getByRole("button", { name: "Sair" });
const comAnel = (elemento: Element) => elemento.matches(":focus-visible");

test.describe("a lista das arquivadas", () => {
  test("pelo mouse e pelo teclado: o foco vai para a lista que entra, e volta com a pessoa", async ({
    page,
  }) => {
    await entrar(page);
    await botao(page).click();
    await expect(arquivadas(page)).toBeFocused();
    expect(await arquivadas(page).evaluate(comAnel)).toBe(false);
    await expect(arquivadas(page).getByRole("link")).toHaveText([ANTIGA, /^Conferência/]);
    expect(await violacoes(page)).toEqual([]);

    await arquivadas(page).getByRole("link", { name: ANTIGA }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(ANTIGA);
    await expect(page.getByRole("banner").getByText("Arquivada", { exact: true })).toBeVisible();
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(await violacoes(page)).toEqual([]);

    await page.getByRole("button", { name: "Voltar para as conversas" }).click();
    await expect(botao(page)).toBeFocused();
    await expect(lista(page).getByRole("link", { name: NOME })).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(arquivadas(page)).toBeFocused();
    expect(await arquivadas(page).evaluate(comAnel)).toBe(true);
    // A seta de voltar é a primeira da lista.
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(botao(page)).toBeFocused();
  });

  test("o rodapé e o aviso não saem do lugar quando a lista troca", async ({ page }) => {
    await semPrazoNosAvisos(page);
    await entrar(page);
    await lista(page).getByRole("link", { name: NOME }).hover();
    await page.getByRole("button", { name: `Opções de ${NOME}` }).click();
    await page.getByRole("menuitem", { name: "Excluir" }).click();
    await page.getByRole("button", { name: "Excluir conversa" }).click();
    const aviso = page.getByRole("group", { name: `Conversa excluída. ${NOME}` });
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    await expect(aviso).toBeVisible();
    await expect(aviso).toHaveCSS("transform", "none");
    const lugares = await Promise.all([aviso, botao(page), sair(page)].map(porOndePassa));
    // O segundo clique de um duplo não desfaz o primeiro.
    await botao(page).dblclick();
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toBeVisible();
    await botao(page).click();
    await expect(lista(page).getByRole("link", { name: "Cálculo do imposto devido" })).toBeVisible();
    for (const passou of lugares) expect(await passou()).toHaveLength(1);
  });

  test("a janela muda de largura: a barra mostra a mesma lista que o menu mostrava", async ({ page }) => {
    await page.setViewportSize({ width: 800, height: 800 });
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).click();
    await botao(page).click();
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toBeVisible();
    await page.setViewportSize({ width: 1330, height: 800 });
    await expect(page.getByRole("dialog", { name: "Menu" })).toHaveCount(0);
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toBeVisible();
    await expect(lista(page)).toHaveCount(0);
  });
});

test.describe("no celular", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("tudo cabe no dedo e fica alinhado, e a conversa nova volta para a lista principal", async ({
    page,
  }) => {
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    const gaveta = page.getByRole("dialog", { name: "Menu" });
    await botao(page).tap();
    await expect(gaveta.getByRole("link", { name: ANTIGA })).toBeVisible();
    const voltar = page.getByRole("button", { name: "Voltar para as conversas" });
    const titulo = gaveta.getByRole("heading", { name: "Arquivadas" });
    const novaConversa = gaveta.getByRole("link", { name: "Nova conversa", exact: true });
    const texto = novaConversa.getByText("Nova conversa");
    // As medidas valem com o menu e a lista já parados no lugar.
    await expect(async () => {
      expect((await botao(page).boundingBox())!.height).toBeGreaterThanOrEqual(40);
      const { width, height } = (await voltar.boundingBox())!;
      expect(Math.min(width, height)).toBeGreaterThanOrEqual(40);
      // A seta e o título seguem o alinhamento das linhas de cima.
      expect((await titulo.boundingBox())!.x).toBeCloseTo((await texto.boundingBox())!.x, 0);
    }).toPass({ timeout: 5_000 });
    expect(await violacoes(page)).toEqual([]);

    await novaConversa.tap();
    await expect(gaveta).toBeHidden();
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await expect(gaveta.getByRole("link", { name: NOME })).toBeVisible();
    await expect(gaveta.getByRole("link", { name: ANTIGA })).toHaveCount(0);
  });

  test("com o celular deitado, o rodapé é uma linha só, e a lista não perde altura", async ({ page }) => {
    await page.setViewportSize({ width: 740, height: 320 });
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    const [deArquivadas, deSair] = [(await botao(page).boundingBox())!, (await sair(page).boundingBox())!];
    expect(deArquivadas.y + deArquivadas.height).toBeLessThanOrEqual(320);
    expect(deArquivadas.y + deArquivadas.height / 2).toBeCloseTo(deSair.y + deSair.height / 2, 0);
    const daLista = (await lista(page).boundingBox())!;
    expect(320 - daLista.y - daLista.height).toBeLessThan(50);
    await botao(page).tap();
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toBeInViewport({ ratio: 1 });
    expect(await violacoes(page)).toEqual([]);
  });

  for (const [caso, tamanho] of [
    ["em pé", { width: 390, height: 844 }],
    ["deitado", { width: 740, height: 320 }],
  ] as const)
    test(`com o celular ${caso}, a falha ao sair cabe na tela, e os botões do rodapé não saem do lugar`, async ({
      page,
    }) => {
      await page.route("**/api/v1/sessao", (rota) =>
        rota.request().method() === "DELETE" ? rota.abort() : rota.fallback(),
      );
      await page.setViewportSize(tamanho);
      await entrar(page);
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      // Com o menu parado no lugar.
      await sair(page).tap({ trial: true });
      const lugares = () => Promise.all([botao(page), sair(page)].map((um) => um.boundingBox()));
      const antes = await lugares();
      await sair(page).tap();
      const gaveta = page.getByRole("dialog", { name: "Menu" });
      await expect(gaveta.getByText("Não foi possível sair.")).toBeInViewport({ ratio: 1 });
      await expect(gaveta.getByRole("button", { name: "Tentar de novo" })).toBeInViewport({ ratio: 1 });
      expect(await lugares()).toEqual(antes);
    });
});
