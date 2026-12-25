import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { violacoes } from "./apoio.ts";

// O ajudante que os outros testes usam para conferir a acessibilidade: ele não pode acusar o que só
// existe no meio de um fade, nem deixar passar um defeito da tela parada.
test.describe("varredura de acessibilidade", () => {
  const CONTRASTE = [expect.stringMatching(/^color-contrast: h1$/)];
  const analisar = AxeBuilder.prototype.analyze;

  /** Mexe na tela dentro da varredura: logo antes ou logo depois de o axe olhar para ela. */
  function noMeioDaVarredura({
    antes,
    depois,
  }: {
    antes?: () => Promise<void>;
    depois?: () => Promise<void>;
  }) {
    AxeBuilder.prototype.analyze = async function (this: AxeBuilder) {
      await antes?.();
      const resultado = await analisar.call(this);
      await depois?.();
      return resultado;
    };
  }

  const comFade = (page: Page) =>
    page.locator("h1").evaluate((el) => void el.animate({ opacity: [0.2, 1] }, 5000));
  const comOpacidade = (page: Page, opacidade: string) =>
    page.locator("h1").evaluate((el, valor) => void (el.style.opacity = valor), opacidade);

  test.beforeEach(async ({ page }) => {
    await page.goto("/login");
    await expect(page.getByRole("heading", { name: "Entrar" })).toBeVisible();
  });

  test.afterEach(() => {
    AxeBuilder.prototype.analyze = analisar;
  });

  test("não acusa o contraste de um fade que já corria", async ({ page }) => {
    await comFade(page);
    expect(await violacoes(page)).toEqual([]);
  });

  test("não acusa o contraste de um fade que começa durante ela", async ({ page }) => {
    // Como o da conversa criada por outro teste, que entra na lista nessa hora.
    noMeioDaVarredura({ antes: () => comFade(page) });
    expect(await violacoes(page)).toEqual([]);
  });

  test("acusa o contraste que fica na tela parada", async ({ page }) => {
    await comOpacidade(page, "0.2");
    expect(await violacoes(page)).toEqual(CONTRASTE);
  });

  test("acusa o defeito que a tela troca logo depois da leitura", async ({ page }) => {
    // Como o do título provisório, que dá lugar ao definitivo.
    await comOpacidade(page, "0.2");
    noMeioDaVarredura({ depois: () => comOpacidade(page, "1") });
    expect(await violacoes(page)).toEqual(CONTRASTE);
  });
});
