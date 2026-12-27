import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { ID_DEMO } from "../mocks/dados.ts";
import {
  NOME_MOCK,
  SENHA_COMUM_MOCK,
  SENHA_MOCK,
  SENHA_TEMPORARIA_MOCK,
  USUARIO_MOCK,
} from "../mocks/handlers.ts";
import { violacoes } from "./apoio.ts";

const NOVA = "um gato dorme na varanda";
const contaNova = () => `${USUARIO_MOCK}+nova-${randomUUID()}`;

const dialogo = (page: Page) => page.getByRole("alertdialog", { name: "Crie a sua senha" });
const temporaria = (page: Page) => page.getByLabel("Senha temporária");
const nova = (page: Page) => page.getByLabel("Senha nova", { exact: true });
const repetida = (page: Page) => page.getByLabel("Repita a senha nova");
const conversas = (page: Page) => page.getByRole("navigation", { name: "Conversas" }).getByRole("link");

async function entrar(page: Page, usuario: string, senha: string) {
  await page.goto("/login");
  await page.getByLabel("Usuário").fill(usuario);
  await page.getByLabel("Senha").fill(senha);
  await page.getByRole("button", { name: "Entrar" }).click();
}

/** O que a página pede à API, fora da sessão. */
function anotarDados(page: Page): string[] {
  const pedidos: string[] = [];
  page.on("request", (pedido) => {
    const { pathname } = new URL(pedido.url());
    if (pathname.startsWith("/api/v1/") && !pathname.startsWith("/api/v1/sessao")) pedidos.push(pathname);
  });
  return pedidos;
}

test("primeiro acesso, só pelo teclado: o app carrega com a senha criada, e a temporária não entra mais", async ({
  page,
}) => {
  const usuario = contaNova();
  const dados = anotarDados(page);
  await page.goto("/login");
  await expect(page.getByRole("button", { name: "Entrar" })).toBeEnabled();
  await page.getByLabel("Usuário").focus();
  await page.keyboard.type(usuario);
  await page.keyboard.press("Tab");
  await page.keyboard.type(SENHA_TEMPORARIA_MOCK);
  await page.keyboard.press("Enter");

  await expect(temporaria(page)).toBeFocused();
  await page.keyboard.press("Escape");
  await page.keyboard.press("ControlOrMeta+K");
  await page.mouse.click(5, 5);
  await expect(temporaria(page)).toBeFocused();
  expect(await violacoes(page)).toEqual([]);

  await page.keyboard.type(SENHA_TEMPORARIA_MOCK);
  await nova(page).focus();
  await page.keyboard.type(SENHA_COMUM_MOCK);
  await repetida(page).focus();
  await page.keyboard.type(SENHA_COMUM_MOCK);
  await page.keyboard.press("Enter");
  await expect(page.getByText("É fácil de adivinhar.")).toBeVisible();
  await expect(nova(page)).toBeFocused();
  expect(await violacoes(page)).toEqual([]);

  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.type(NOVA);
  await repetida(page).focus();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.type(NOVA);
  expect(dados).toEqual([]);
  await page.keyboard.press("Enter");
  await expect(dialogo(page)).toHaveCount(0);
  await expect(conversas(page).first()).toBeVisible();
  await expect(page.locator("#conteudo textarea")).toBeFocused();

  await page.getByRole("button", { name: "Sair" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await entrar(page, usuario, SENHA_TEMPORARIA_MOCK);
  await expect(page.getByText("Usuário ou senha incorretos.")).toBeVisible();
  await entrar(page, usuario, NOVA);
  await expect(conversas(page).first()).toBeVisible();
  await expect(dialogo(page)).toHaveCount(0);
});

test("quem recarrega antes de trocar encontra o diálogo em qualquer endereço, e pode sair", async ({
  page,
}) => {
  await entrar(page, contaNova(), SENHA_TEMPORARIA_MOCK);
  await expect(dialogo(page)).toBeVisible();
  const dados = anotarDados(page);
  for (const endereco of ["/", `/conversas/${ID_DEMO}`]) {
    await page.goto(endereco);
    await expect(temporaria(page)).toBeFocused();
  }
  expect(dados).toEqual([]);
  await temporaria(page).fill(SENHA_TEMPORARIA_MOCK);
  await nova(page).fill(NOVA);
  await repetida(page).fill(NOVA);
  await page.getByRole("button", { name: "Salvar e continuar" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Tipos de ativo por contribuinte");

  await entrar(page, contaNova(), SENHA_TEMPORARIA_MOCK);
  await dialogo(page).getByRole("button", { name: "Sair" }).click();
  await expect(page).toHaveURL(/\/login$/);
});

for (const [onde, viewport] of [
  ["na barra lateral", { width: 1366, height: 700 }],
  ["na gaveta do celular", { width: 390, height: 844 }],
] as const) {
  test(`trocar a senha no menu da conta, ${onde}`, async ({ page }) => {
    const usuario = `${USUARIO_MOCK}+${randomUUID()}`;
    await page.setViewportSize(viewport);
    await entrar(page, usuario, SENHA_MOCK);
    await expect(page.locator("#conteudo textarea")).toBeVisible();
    if (viewport.width < 1024) await page.getByRole("button", { name: "Abrir menu" }).click();
    const conta = page.getByRole("button", { name: `Conta de ${NOME_MOCK}` });
    await conta.click();
    await page.getByRole("menuitem", { name: "Trocar senha" }).click();
    await expect(page.getByLabel("Senha atual")).toBeFocused();
    expect(await violacoes(page)).toEqual([]);
    await page.getByLabel("Senha atual").fill(SENHA_MOCK);
    await nova(page).fill(NOVA);
    await repetida(page).fill(NOVA);
    await page.getByRole("button", { name: "Trocar senha" }).click();
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    await expect(conta).toBeFocused();
    await page.getByRole("button", { name: "Sair" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await entrar(page, usuario, SENHA_MOCK);
    await expect(page.getByText("Usuário ou senha incorretos.")).toBeVisible();
    await entrar(page, usuario, NOVA);
    await expect(page.locator("#conteudo textarea")).toBeVisible();
  });
}

for (const [largura, height] of [
  [1366, 700],
  [390, 844],
  [320, 568],
] as const) {
  test(`a ${largura} px, nada muda de lugar com o erro nem com a falha`, async ({ page }) => {
    await page.setViewportSize({ width: largura, height });
    await entrar(page, contaNova(), SENHA_TEMPORARIA_MOCK);
    const salvar = page.getByRole("button", { name: "Salvar e continuar" });
    await expect(temporaria(page)).toBeFocused();
    await temporaria(page).fill(SENHA_TEMPORARIA_MOCK);
    await dialogo(page).evaluate((no) => Promise.all(no.getAnimations().map((a) => a.finished)));
    const sair = dialogo(page).getByRole("button", { name: "Sair" });
    // Dentro do diálogo: na tela baixa, ele rola até o campo com o foco.
    const lugares = async () => {
      const { y: topo } = (await dialogo(page).boundingBox())!;
      const alvos = [temporaria(page), nova(page), repetida(page), salvar, sair];
      return Promise.all(alvos.map(async (alvo) => Math.round((await alvo.boundingBox())!.y - topo)));
    };
    const antes = await lugares();
    for (const senha of ["curta", "Helena Prado 2026", `${SENHA_TEMPORARIA_MOCK} 1`, "ab ".repeat(50)]) {
      await nova(page).fill(senha);
      await repetida(page).fill("outra");
      await nova(page).focus();
      await repetida(page).focus();
      await expect(nova(page)).toHaveAttribute("aria-invalid", "true");
      expect(await lugares()).toEqual(antes);
    }
    await temporaria(page).fill("uma-temporaria-errada");
    await nova(page).fill(NOVA);
    await repetida(page).fill(NOVA);
    await salvar.click();
    await expect(temporaria(page)).toBeFocused();
    expect(await lugares()).toEqual(antes);
    await page.route("**/api/v1/sessao/senha", (rota) => rota.abort());
    await nova(page).fill(NOVA);
    await repetida(page).fill(NOVA);
    await salvar.click();
    await expect(page.getByText("Não foi possível confirmar, e a senha")).toBeVisible();
    expect(await lugares()).toEqual(antes);
    const sobra = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(sobra).toBeLessThanOrEqual(0);
  });
}
