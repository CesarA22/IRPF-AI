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

/** Espera acabar o que tem fim. Os pontos do andamento e os esqueletos se repetem para sempre. */
async function semMovimento(page: Page): Promise<void> {
  await page.waitForFunction(() =>
    document
      .getAnimations()
      .every((a) => a.playState !== "running" || a.effect?.getComputedTiming().endTime === Infinity),
  );
}

/**
 * Violações de acessibilidade (WCAG 2.1 A e AA, contraste incluído) na tela parada. No meio de um
 * fade, o contraste do texto é o de um quadro de passagem, que ninguém lê.
 *
 * Um fade pode começar durante a varredura: o mock é um só para todos os testes, e a conversa criada
 * por outro entra na lista. Por isso, o que ela acusa é conferido de novo. O que é defeito continua lá.
 */
export async function violacoes(page: Page): Promise<string[]> {
  for (let vez = 1; ; vez += 1) {
    await semMovimento(page);
    const varredura = new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]);
    const { violations } = await varredura.analyze();
    if (violations.length > 0 && vez < 3) continue;
    return violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
  }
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
