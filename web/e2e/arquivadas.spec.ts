import { expect, test, type Page } from "@playwright/test";
import { NOME_MOCK } from "../mocks/handlers.ts";
import { emCameraLenta, entrar, porOndePassa, semPrazoNosAvisos, violacoes } from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const ANTIGA = "Carnê-leão de aluguéis";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas", exact: true });
const arquivadas = (page: Page) => page.getByRole("navigation", { name: "Conversas arquivadas" });
const botao = (page: Page) => page.getByRole("button", { name: "Arquivadas", exact: true });
const sair = (page: Page) => page.getByRole("button", { name: "Sair" });
const comAnel = (elemento: Element) => elemento.matches(":focus-visible");
const gaveta = (page: Page) => page.getByRole("dialog", { name: "Menu" });
const abrirMenu = (page: Page) => page.getByRole("button", { name: "Abrir menu" });

/** Sair falha: o pedido não chega à API. */
const semSair = (page: Page) =>
  page.route("**/api/v1/sessao", (rota) =>
    rota.request().method() === "DELETE" ? rota.abort() : rota.fallback(),
  );

/** As duas teclas, a segunda antes do quadro seguinte à primeira: é o que acontece com a página ocupada. */
async function noMesmoQuadro(page: Page, primeira: string, segunda: string) {
  await page.evaluate(() => {
    const ocupar = () => {
      const ate = performance.now() + 200;
      while (performance.now() < ate);
    };
    window.addEventListener("keydown", ocupar, { capture: true, once: true });
  });
  await Promise.all([page.keyboard.press(primeira), page.keyboard.press(segunda)]);
}

/** Quem está com o foco, e se está inteiro à vista: em cima, no meio e embaixo, é nele que o toque cairia. */
const comOFoco = (page: Page) =>
  page.evaluate(() => {
    const ativo = document.activeElement as HTMLElement;
    const { x, y, width, height } = ativo.getBoundingClientRect();
    const alturas = [y + 2, y + height / 2, y + height - 2];
    const aVista = alturas.every((em) => ativo.contains(document.elementFromPoint(x + width / 2, em)));
    return `${ativo.ariaLabel ?? ativo.innerText}${aVista ? "" : " (encoberto)"}`;
  });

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
    await abrirMenu(page).click();
    await botao(page).click();
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toBeVisible();
    await page.setViewportSize({ width: 1330, height: 800 });
    await expect(page.getByRole("dialog", { name: "Menu" })).toHaveCount(0);
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toBeVisible();
    await expect(lista(page)).toHaveCount(0);
  });
});

test("passando depressa pelo teclado, a dica de um botão não fica por cima de quem recebe o foco", async ({
  page,
}) => {
  await entrar(page);
  const marca = page.getByRole("link", { name: "IRPF AI, nova conversa" });
  const dica = page.getByRole("tooltip");
  await marca.focus();
  await emCameraLenta(page);
  await page.keyboard.press("Tab");
  await expect(dica).toHaveText("Recolher barra lateral");
  await page.keyboard.press("Shift+Tab");
  await expect(dica).toHaveCount(0);

  await noMesmoQuadro(page, "Tab", "Shift+Tab");
  await expect(marca).toBeFocused();
  expect(await dica.count()).toBe(0);
});

test.describe("no celular", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("tudo cabe no dedo e fica alinhado, e a conversa nova volta para a lista principal", async ({
    page,
  }) => {
    await entrar(page);
    await abrirMenu(page).tap();
    await botao(page).tap();
    await expect(gaveta(page).getByRole("link", { name: ANTIGA })).toBeVisible();
    const voltar = page.getByRole("button", { name: "Voltar para as conversas" });
    const titulo = gaveta(page).getByRole("heading", { name: "Arquivadas" });
    const novaConversa = gaveta(page).getByRole("link", { name: "Nova conversa", exact: true });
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
    await expect(gaveta(page)).toBeHidden();
    await abrirMenu(page).tap();
    await expect(gaveta(page).getByRole("link", { name: NOME })).toBeVisible();
    await expect(gaveta(page).getByRole("link", { name: ANTIGA })).toHaveCount(0);
  });

  test("com o celular deitado, o rodapé é uma linha só, e a lista não perde altura", async ({ page }) => {
    await page.setViewportSize({ width: 740, height: 320 });
    await entrar(page);
    await abrirMenu(page).tap();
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
      await semSair(page);
      await page.setViewportSize(tamanho);
      await entrar(page);
      await abrirMenu(page).tap();
      // Com o menu parado no lugar.
      await sair(page).tap({ trial: true });
      const lugares = () => Promise.all([botao(page), sair(page)].map((um) => um.boundingBox()));
      const antes = await lugares();
      await sair(page).tap();
      await expect(gaveta(page).getByText("Não foi possível sair.")).toBeInViewport({ ratio: 1 });
      await expect(gaveta(page).getByRole("button", { name: "Tentar de novo" })).toBeInViewport({ ratio: 1 });
      expect(await lugares()).toEqual(antes);
      // A lista continua com uma linha.
      expect((await lista(page).boundingBox())!.height).toBeGreaterThanOrEqual(40);
    });

  test("com o menu fechando, nada nele recebe foco nem tecla: o Enter depois do Esc não troca a lista", async ({
    page,
  }) => {
    await entrar(page);
    await abrirMenu(page).tap();
    for (const [deAgora, daOutra] of [
      [NOME, ANTIGA],
      [ANTIGA, NOME],
    ] as const) {
      await expect(gaveta(page).getByRole("link", { name: deAgora })).toBeVisible();
      await botao(page).focus();
      const noRitmoNormal = await emCameraLenta(page);
      await noMesmoQuadro(page, "Escape", "Enter");
      await expect(gaveta(page)).toHaveAttribute("data-state", "closed");
      for (let vez = 0; vez < 3; vez++) {
        await page.keyboard.press("Tab");
        expect(await gaveta(page).evaluate((no) => no.contains(document.activeElement))).toBe(false);
      }
      await noRitmoNormal();
      await expect(gaveta(page)).toHaveCount(0);

      await abrirMenu(page).tap();
      await expect(gaveta(page).getByRole("link", { name: deAgora })).toBeVisible();
      await botao(page).focus();
      await page.keyboard.press("Enter");
      await expect(gaveta(page).getByRole("link", { name: daOutra })).toBeVisible();
    }
  });

  test("com o celular deitado, um aviso e a falha ao sair: quem recebe o foco está sempre à vista", async ({
    page,
  }) => {
    await semPrazoNosAvisos(page);
    await semSair(page);
    await page.setViewportSize({ width: 740, height: 320 });
    await entrar(page);
    await abrirMenu(page).tap();
    await page.getByRole("button", { name: `Opções de ${NOME}` }).tap();
    await page.getByRole("menuitem", { name: "Excluir" }).tap();
    await page.getByRole("button", { name: "Excluir conversa" }).tap();
    const desfazer = page.getByRole("button", { name: "Desfazer" });
    await desfazer.tap({ trial: true });
    const lugares = () => Promise.all([botao(page), sair(page)].map((um) => um.boundingBox()));
    const antes = await lugares();
    await sair(page).tap();
    await expect(gaveta(page).getByText("Não foi possível sair.")).toBeInViewport({ ratio: 1 });
    for (const um of [desfazer, botao(page), sair(page)]) await expect(um).toBeInViewport({ ratio: 1 });
    expect(await lugares()).toEqual(antes);

    await botao(page).focus();
    await page.keyboard.press("Enter");
    await expect(arquivadas(page)).toBeFocused();
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toBeAttached();
    const OUTRA = "Conferência do informe de rendimentos";
    const volta = [
      "Voltar para as conversas",
      ...[ANTIGA, OUTRA].flatMap((nome) => [nome, `Opções de ${nome}`]),
      "Desfazer",
      "Tentar de novo",
      "Arquivadas",
      `Conta de ${NOME_MOCK}`,
      "Sair",
      "IRPF AI, nova conversa",
      "Fechar menu",
      "Nova conversa",
      "Buscar",
    ];
    const percorrer = async (tecla: string) => {
      const passou: string[] = [];
      while (passou.length < volta.length) {
        await page.keyboard.press(tecla);
        passou.push(await comOFoco(page));
      }
      return passou;
    };
    // O menor é o de um celular pequeno, com as barras do navegador.
    for (const tamanho of [
      { width: 740, height: 320 },
      { width: 568, height: 232 },
    ]) {
      await page.setViewportSize(tamanho);
      expect(await percorrer("Tab")).toEqual(volta);
      expect(await percorrer("Shift+Tab")).toEqual([...volta.slice(0, -1).reverse(), volta.at(-1)]);
    }

    // Quem usa a roda ou o dedo também chega ao que está em cima, e volta.
    const fechar = gaveta(page).getByRole("button", { name: "Fechar menu" });
    await sair(page).focus();
    await expect(fechar).not.toBeInViewport();
    await sair(page).hover();
    await page.mouse.wheel(0, -400);
    await expect(fechar).toBeInViewport({ ratio: 1 });
    await expect(sair(page)).not.toBeInViewport();
    await page.mouse.wheel(0, 400);
    await expect(sair(page)).toBeInViewport({ ratio: 1 });
    // O dedo parte do aviso, que é o que sobra em cima nesta altura, e desce duas vezes.
    const { x, y } = (await desfazer.boundingBox())!;
    const protocolo = await page.context().newCDPSession(page);
    const dedo = (type: "touchStart" | "touchMove", desceu: number) =>
      protocolo.send("Input.dispatchTouchEvent", { type, touchPoints: [{ x: x + 20, y: y + 20 + desceu }] });
    for (let vez = 0; vez < 2; vez++) {
      await dedo("touchStart", 0);
      for (let desceu = 20; desceu <= 160; desceu += 20) await dedo("touchMove", desceu);
      await protocolo.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    }
    await expect(fechar).toBeInViewport({ ratio: 1 });
    await expect(desfazer).toBeVisible();
    expect(await violacoes(page)).toEqual([]);
  });
});
