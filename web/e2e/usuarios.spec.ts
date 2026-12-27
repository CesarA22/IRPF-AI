import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { NOME_MOCK } from "../mocks/handlers.ts";
import { entrar, violacoes } from "./apoio.ts";

const NOVA = "um gato dorme na varanda";
const linha = (page: Page, nome: string) => page.getByRole("row", { name: new RegExp(nome) });

async function abrirUsuarios(page: Page, estreita = false) {
  await entrar(page);
  if (estreita) await page.getByRole("button", { name: "Abrir menu" }).click();
  await page.getByRole("button", { name: `Conta de ${NOME_MOCK}` }).click();
  await page.getByRole("menuitem", { name: "Usuários" }).click();
  await expect(page).toHaveURL(/\/usuarios$/);
  await expect(linha(page, NOME_MOCK)).toBeVisible();
}

test("do cadastro ao primeiro acesso: criar, entrar com a temporária, redefinir e desativar", async ({
  page,
  browser,
}) => {
  const login = `ana-${randomUUID().slice(0, 8)}`;
  await abrirUsuarios(page);
  expect(await violacoes(page)).toEqual([]);

  await page.getByRole("button", { name: "Novo usuário" }).click();
  await expect(page.getByLabel("Nome", { exact: true })).toBeFocused();
  expect(await violacoes(page)).toEqual([]);
  await page.getByLabel("Nome", { exact: true }).fill("Ana Lima");
  await page.getByLabel("Usuário", { exact: true }).fill(login);
  await page.getByRole("button", { name: "Criar usuário" }).click();
  const campo = page.getByLabel("Senha temporária");
  await expect(campo).toBeFocused();
  expect(await violacoes(page)).toEqual([]);
  const senha = await campo.inputValue();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Concluir" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  await expect(linha(page, "Ana Lima")).toContainText("Ainda não entrou");

  // Quem recebeu a senha, em outro navegador.
  const contexto = await browser.newContext();
  const ana = await contexto.newPage();
  await ana.goto("/login");
  await ana.getByLabel("Usuário").fill(login);
  await ana.getByLabel("Senha").fill(senha);
  await ana.getByRole("button", { name: "Entrar" }).click();
  await ana.getByLabel("Senha temporária").fill(senha);
  await ana.getByLabel("Senha nova", { exact: true }).fill(NOVA);
  await ana.getByLabel("Repita a senha nova").fill(NOVA);
  await ana.getByRole("button", { name: "Salvar e continuar" }).click();
  await expect(ana.getByRole("alertdialog")).toHaveCount(0);
  await ana.getByRole("button", { name: "Conta de Ana Lima" }).click();
  await expect(ana.getByRole("menuitem")).toHaveText(["Trocar senha"]);
  // Até a sessão dizer quem é, nem o HTML nem a tela contam que a página existe.
  expect(await (await ana.request.get("/usuarios")).text()).not.toMatch(/usuário/i);
  let soltar = () => {};
  const solta = new Promise<void>((resolver) => (soltar = resolver));
  await ana.route("**/api/v1/sessao", async (rota) => {
    await solta;
    await rota.continue();
  });
  const pedida = ana.waitForRequest("**/api/v1/sessao");
  await ana.goto("/usuarios");
  await pedida;
  await expect(ana.locator("main[aria-busy]")).toBeVisible();
  await expect(ana.getByText(/usuário/i)).toHaveCount(0);
  await expect(ana.getByRole("table")).toHaveCount(0);
  soltar();
  await expect(ana.getByRole("heading", { name: "Página não encontrada" })).toBeVisible();

  await page.reload();
  await expect(linha(page, "Ana Lima")).toContainText("Ativa");
  await page.getByRole("button", { name: "Opções de Ana Lima" }).click();
  await page.getByRole("menuitem", { name: "Redefinir senha" }).click();
  await expect(page.getByRole("button", { name: "Voltar" })).toBeFocused();
  await page.getByRole("button", { name: "Redefinir senha" }).click();
  await expect(campo).not.toHaveValue(senha);
  await page.getByRole("button", { name: "Concluir" }).click();
  await ana.goto("/");
  await expect(ana).toHaveURL(/\/login$/);

  const antes = await linha(page, NOME_MOCK).boundingBox();
  await page.getByRole("button", { name: "Opções de Ana Lima" }).click();
  await page.getByRole("menuitem", { name: "Desativar" }).click();
  await page.getByRole("button", { name: "Desativar conta" }).click();
  await expect(linha(page, "Ana Lima")).toContainText("Desativada");
  // A situação muda de altura, e as outras contas ficam onde estavam.
  expect(await linha(page, NOME_MOCK).boundingBox()).toEqual(antes);
  await contexto.close();
});

test("o admin muda o próprio nome, e a saudação já usa o novo", async ({ page }) => {
  await abrirUsuarios(page);
  await page.getByRole("button", { name: `Opções de ${NOME_MOCK}` }).click();
  await page.getByRole("menuitem", { name: "Editar nome" }).click();
  await expect(page.getByLabel("Nome", { exact: true })).toBeFocused();
  expect(await violacoes(page)).toEqual([]);
  // O nome de antes vem selecionado: basta escrever por cima.
  await page.keyboard.type("Bruna Reis");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  await expect(linha(page, "Bruna Reis")).toContainText("Você");
  await expect(page.getByRole("button", { name: "Opções de Bruna Reis" })).toBeFocused();
  await page.getByRole("link", { name: /^Nova conversa/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Bruna");
  await expect(page.getByRole("button", { name: "Conta de Bruna Reis" })).toBeVisible();
});

for (const width of [390, 320]) {
  test(`a ${width} px, a tabela e o diálogo cabem na tela`, async ({ page }) => {
    await page.setViewportSize({ width, height: 640 });
    await abrirUsuarios(page, true);
    await page.getByRole("button", { name: "Novo usuário" }).click();
    await page.getByLabel("Nome", { exact: true }).fill("Maria Aparecida dos Santos Albuquerque Figueiredo");
    await page.getByLabel("Usuário", { exact: true }).fill(`maria.${randomUUID()}`);
    await page.getByRole("button", { name: "Criar usuário" }).click();
    await expect(page.getByRole("button", { name: "Copiar senha" })).toBeInViewport({ ratio: 1 });
    await page.getByRole("button", { name: "Concluir" }).click();
    const opcoes = page.getByRole("button", { name: /^Opções de Maria/ });
    await expect(opcoes).toBeInViewport({ ratio: 1 });
    const sobra = await page.evaluate(() => {
      const main = document.querySelector("main")!;
      return Math.max(main.scrollWidth - main.clientWidth, document.documentElement.scrollWidth - innerWidth);
    });
    expect(sobra).toBeLessThanOrEqual(0);
    expect(await violacoes(page)).toEqual([]);
  });
}
