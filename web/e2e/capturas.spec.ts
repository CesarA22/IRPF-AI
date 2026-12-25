/**
 * Capturas para a aprovação visual (issue #61). Não fazem parte do e2e normal:
 *   CAPTURAS_DIR="<pasta>" pnpm capturas
 */
import path from "node:path";
import { expect, test } from "@playwright/test";
import { ID_DEMO } from "../mocks/dados.ts";
import { USUARIO_MOCK } from "../mocks/handlers.ts";
import { abrirConversa, entrar } from "./apoio.ts";

// Fora de test-results, que o Playwright apaga a cada execução.
const PASTA = process.env.CAPTURAS_DIR ?? ".capturas";
const arquivo = (nome: string) => path.join(PASTA, nome);

test.describe("capturas", () => {
  test.describe("desktop", () => {
    test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

    test("01: barra lateral com conversas", async ({ page }) => {
      await entrar(page, USUARIO_MOCK);
      await expect(page.getByRole("link", { name: "Tipos de ativo por contribuinte" })).toBeVisible();
      await page.getByRole("button", { name: "Quais tipos de ativo existem" }).click();
      await page.getByRole("link", { name: "Ranking de complexidade dos dossiês" }).hover();
      await page.screenshot({ path: arquivo("01-barra-lateral.png") });
    });

    test("02: conversa com resposta e citações", async ({ page }) => {
      await entrar(page, USUARIO_MOCK);
      await abrirConversa(page, ID_DEMO);
      await expect(async () => {
        await page
          .getByRole("button", { name: /^Fonte 3:/ })
          .first()
          .click();
        await expect(page.getByRole("complementary", { name: "Fontes da resposta" })).toBeVisible({
          timeout: 1000,
        });
      }).toPass();
      await page.waitForTimeout(400); // o painel termina de abrir
      await page.screenshot({ path: arquivo("02-conversa-com-citacoes.png") });
    });

    test("extra: login", async ({ page }) => {
      await page.goto("/login");
      await page.getByLabel("Usuário").fill("consultor");
      await page.screenshot({ path: arquivo("04-login.png") });
    });
  });

  test.describe("celular", () => {
    test.use({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, hasTouch: true, isMobile: true });

    test("03: conversa no celular", async ({ page }) => {
      await entrar(page, USUARIO_MOCK);
      await abrirConversa(page, ID_DEMO);
      await page.screenshot({ path: arquivo("03-mobile-conversa.png") });
    });

    test("03b: menu no celular", async ({ page }) => {
      await entrar(page, USUARIO_MOCK);
      await abrirConversa(page, ID_DEMO);
      // O clique só vale depois da hidratação: repete até a gaveta abrir.
      await expect(async () => {
        await page.getByRole("button", { name: "Abrir menu" }).click();
        await expect(page.getByRole("dialog", { name: "Menu" })).toBeVisible({ timeout: 1000 });
      }).toPass();
      await page.waitForTimeout(400); // a gaveta termina de abrir
      await page.screenshot({ path: arquivo("03b-mobile-menu.png") });
    });
  });
});
