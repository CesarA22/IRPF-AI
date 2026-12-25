import { randomUUID } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { SENHA_MOCK, USUARIO_MOCK } from "../mocks/handlers.ts";
import { AGORA } from "../playwright.config.ts";

/** Fixa o relógio do navegador no mesmo instante do mock, para os grupos de data não mudarem. */
export async function fixarRelogio(page: Page): Promise<void> {
  await page.clock.setFixedTime(new Date(AGORA));
}

/**
 * Entra com um usuário só deste teste. Os testes rodam juntos contra o mesmo mock: com um só, as
 * conversas que uns criam empurrariam as mais antigas para fora da primeira página da lista dos outros.
 */
export async function entrar(page: Page, usuario = `${USUARIO_MOCK}+${randomUUID()}`): Promise<void> {
  await fixarRelogio(page);
  await page.goto("/login");
  await page.getByLabel("Usuário").fill(usuario);
  await page.getByLabel("Senha").fill(SENHA_MOCK);
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).toBeVisible();
}

/** Abre a conversa e espera a resposta aparecer. */
export async function abrirConversa(page: Page, id: string): Promise<void> {
  await page.goto(`/conversas/${id}`);
  await expect(page.getByRole("article").first()).toBeVisible();
}

/**
 * Leva direto ao fim todo fade e toda transição, os de agora e os que começarem, até ser parado. Os
 * pontos do andamento e os esqueletos se repetem para sempre, e ficam como estão.
 */
async function semMovimento(page: Page): Promise<() => Promise<void>> {
  const parar = await page.evaluateHandle(() => {
    let quadro = 0;
    const irAoFim = () => {
      for (const animacao of document.getAnimations()) {
        const temFim = animacao.effect?.getComputedTiming().endTime !== Infinity;
        if (temFim && animacao.playState === "running") animacao.finish();
      }
      quadro = requestAnimationFrame(irAoFim);
    };
    irAoFim();
    return () => cancelAnimationFrame(quadro);
  });
  return () => parar.evaluate((cancelar) => cancelar());
}

/**
 * Violações de acessibilidade (WCAG 2.1 A e AA, contraste incluído) na tela como está, sem quadros
 * de passagem: no meio de um fade, o contraste do texto não é o que a pessoa lê. Um fade pode começar
 * durante a varredura, como o da conversa que entra na lista.
 *
 * A varredura é uma só: o que ela acusa vale, mesmo que a tela mude logo depois.
 */
export async function violacoes(page: Page): Promise<string[]> {
  const parar = await semMovimento(page);
  try {
    const varredura = new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]);
    const { violations } = await varredura.analyze();
    return violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
  } finally {
    await parar();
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

/**
 * O que o leitor de tela ouve daqui em diante, na ordem. A região dos avisos tem de já estar na árvore
 * de acessibilidade, vazia: com `display: none` ela só entraria junto com o texto, e o jsdom não vê
 * isso. Quem escuta é este mesmo nó: se a tela seguinte trouxesse outro, nada seria ouvido.
 */
export async function ouvirAnuncios(page: Page): Promise<() => Promise<string[]>> {
  const regiao = page.getByRole("status").and(page.locator("[aria-live]"));
  await expect(regiao).toBeEmpty();
  const ouvidos = await regiao.evaluateHandle((no) => {
    const textos: string[] = [];
    new MutationObserver((mudancas) => {
      for (const { addedNodes } of mudancas)
        for (const novo of addedNodes) textos.push(novo.textContent ?? "");
    }).observe(no, { childList: true, subtree: true });
    return textos;
  });
  return () => ouvidos.jsonValue();
}

/**
 * Quem diz este texto daqui em diante: o papel de cada região viva em que ele entra, na página inteira. Só
 * conta a que está na árvore de acessibilidade: a inerte, a que não aparece e a que está atrás de um
 * diálogo não falam.
 */
export async function quemDiz(page: Page, texto: string): Promise<() => Promise<string[]>> {
  const papeis = await page.evaluateHandle((procurado) => {
    const VIVAS = '[role="alert"], [role="status"], [aria-live]';
    const ditos: string[] = [];
    const ouvir = (regiao: Element, no: Node) => {
      const naArvore = !regiao.closest('[inert], [aria-hidden="true"]') && regiao.checkVisibility();
      if (naArvore && no.textContent?.includes(procurado)) ditos.push(regiao.role ?? "");
    };
    new MutationObserver((mudancas) => {
      for (const { type, target, addedNodes } of mudancas) {
        const dentroDe = (target instanceof Element ? target : target.parentElement)?.closest(VIVAS);
        for (const no of type === "characterData" ? [target] : addedNodes) {
          if (dentroDe) ouvir(dentroDe, no);
          else if (no instanceof Element)
            for (const regiao of [no, ...no.querySelectorAll(VIVAS)])
              if (regiao.matches(VIVAS)) ouvir(regiao, regiao);
        }
      }
    }).observe(document.body, { childList: true, characterData: true, subtree: true });
    return ditos;
  }, texto);
  return () => papeis.jsonValue();
}
