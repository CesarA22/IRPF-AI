import AxeBuilder from "@axe-core/playwright";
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

/** Violações de acessibilidade (WCAG 2.1 A e AA, contraste incluído) na tela como está. */
export async function violacoes(page: Page): Promise<string[]> {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  return violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
}

/**
 * Os cabeçalhos de segurança de uma página: a política de conteúdo com o nonce da requisição e os
 * fixos. `origem` é a política de origem esperada (a do link público é mais estrita).
 */
export function conferirCabecalhos(
  cabecalhos: Record<string, string>,
  { origem = "strict-origin-when-cross-origin" }: { origem?: string } = {},
): void {
  const politica = cabecalhos["content-security-policy"] ?? "";
  const scripts = politica.split(";").find((diretiva) => diretiva.trim().startsWith("script-src")) ?? "";
  expect(scripts.trim()).toMatch(/^script-src 'self' 'nonce-[A-Za-z0-9+/]+={0,2}' 'strict-dynamic'$/);
  expect(politica).toContain("frame-ancestors 'none'");
  expect(politica).toContain("object-src 'none'");
  expect(cabecalhos["x-frame-options"]).toBe("DENY");
  expect(cabecalhos["x-content-type-options"]).toBe("nosniff");
  expect(cabecalhos["referrer-policy"]).toBe(origem);
  expect(cabecalhos["strict-transport-security"]).toBe("max-age=63072000");
  expect(cabecalhos["permissions-policy"]).toContain("camera=()");
  expect(cabecalhos["x-robots-tag"]).toBe("noindex, nofollow");
}
