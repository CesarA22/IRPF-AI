import { expect, type Page } from "@playwright/test";
import { SENHA_MOCK, USUARIO_MOCK } from "../mocks/handlers.ts";
import { AGORA } from "../playwright.config.ts";

/** Fixa o relógio do navegador no mesmo instante do mock, para os grupos de data não mudarem. */
export async function fixarRelogio(page: Page): Promise<void> {
  await page.clock.setFixedTime(new Date(AGORA));
}

export async function entrar(page: Page): Promise<void> {
  await fixarRelogio(page);
  await page.goto("/login");
  await page.getByLabel("Usuário").fill(USUARIO_MOCK);
  await page.getByLabel("Senha").fill(SENHA_MOCK);
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).toBeVisible();
}

/** Abre a conversa e espera a resposta aparecer. */
export async function abrirConversa(page: Page, id: string): Promise<void> {
  await page.goto(`/conversas/${id}`);
  await expect(page.getByRole("article").first()).toBeVisible();
}
