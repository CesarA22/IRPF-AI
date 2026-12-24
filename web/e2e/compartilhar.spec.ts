import { expect, test, type Page } from "@playwright/test";
import { USUARIO_MOCK } from "../mocks/handlers.ts";
import { entrar, violacoes } from "./apoio.ts";

// Cada teste cria a própria conversa: o mock é o mesmo para todos, e um link criado ou revogado
// numa conversa de exemplo mudaria o que os outros testes encontram. Nenhuma pergunta daqui fala
// de "imóvel" nem de "tipos de ativo", que são os títulos que os testes da lista procuram.
const NO_COMPUTADOR = "Quais dossiês têm rendimentos de aluguel?";
const NO_CELULAR = "Quais dossiês têm previdência privada?";

const ENDERECO = /^http:\/\/localhost:\d+\/c\/[A-Za-z0-9_-]{43}$/;

/** Pergunta, espera a resposta e devolve o identificador da conversa criada. */
async function conversaNova(page: Page, pergunta: string): Promise<string> {
  const campo = page.getByRole("textbox", { name: "Pergunta" });
  await campo.fill(pergunta);
  await campo.press("Enter");
  await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
  await expect(page.getByRole("main").getByRole("article", { name: "Resposta do assistente" })).toHaveCount(
    1,
  );
  // Com a resposta inteira na tela, o campo volta a aceitar a pergunta seguinte.
  await expect(page.getByRole("button", { name: "Parar" })).toHaveCount(0);
  return new URL(page.url()).pathname.split("/").at(-1)!;
}

test.describe("diálogo de compartilhar", () => {
  test("pelo teclado: cria o link, copia, o link abre sem sessão; revogar fecha na hora", async ({
    page,
    browser,
    context,
  }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await entrar(page);
    const id = await conversaNova(page, NO_COMPUTADOR);

    const gatilho = page.getByRole("button", { name: "Compartilhar" });
    await gatilho.focus();
    await page.keyboard.press("Enter");
    const dialogo = page.getByRole("dialog", { name: "Compartilhar conversa" });
    await expect(dialogo.getByRole("button", { name: "Criar link" })).toBeFocused();
    expect(await violacoes(page)).toEqual([]);

    // Criar: o endereço aparece, e o foco vai para copiar.
    await page.keyboard.press("Enter");
    const link = dialogo.getByRole("textbox", { name: "Link público" });
    await expect(link).toHaveValue(ENDERECO);
    await expect(dialogo.getByRole("status")).toHaveText("Link criado.");
    await expect(dialogo.getByRole("button", { name: "Copiar link" })).toBeFocused();
    expect(await violacoes(page)).toEqual([]);

    // Copiar: a confirmação aparece no botão e no aviso, e o que foi copiado é o endereço.
    await page.keyboard.press("Enter");
    await expect(dialogo.getByRole("button", { name: "Copiado" })).toBeFocused();
    await expect(dialogo.getByRole("status")).toHaveText("Link copiado.");
    const endereco = await page.evaluate(() => navigator.clipboard.readText());
    expect(endereco).toBe(await link.inputValue());
    // Nada da conta nem da conversa vai no link: só a origem do app e o token.
    const { origin, pathname, search, hash } = new URL(endereco);
    expect(origin).toBe(new URL(page.url()).origin);
    expect(search + hash).toBe("");
    expect(pathname).not.toContain(id);
    expect(endereco).not.toContain(USUARIO_MOCK);

    // Sem sessão, o link abre a conversa só para leitura.
    const anonimo = await (await browser.newContext()).newPage();
    const aberta = await anonimo.goto(endereco);
    expect(aberta?.status()).toBe(200);
    await expect(anonimo.getByRole("article").first()).toBeVisible();
    await expect(anonimo.getByRole("textbox")).toHaveCount(0);
    await expect(anonimo.getByRole("button")).toHaveCount(0);
    await expect(anonimo.getByText(USUARIO_MOCK)).toHaveCount(0);
    // A pergunta chega resumida pela API, e não como foi digitada.
    await expect(anonimo.getByText(NO_COMPUTADOR)).toHaveCount(0);

    // Revogar pede confirmação, com o foco em voltar.
    await dialogo.getByRole("button", { name: "Revogar link" }).click();
    await expect(dialogo.getByRole("group", { name: "Revogar o link?" })).toBeVisible();
    await expect(dialogo.getByRole("button", { name: "Voltar" })).toBeFocused();
    expect(await violacoes(page)).toEqual([]);
    // O link continua abrindo enquanto ninguém confirma.
    expect((await anonimo.reload())?.status()).toBe(200);

    await dialogo.getByRole("button", { name: "Revogar link" }).click();
    await expect(dialogo.getByRole("status")).toHaveText("Link revogado. Ele não abre mais.");
    await expect(dialogo.getByRole("button", { name: "Criar link" })).toBeFocused();
    await expect(link).toHaveCount(0);

    // Na hora: a mesma página neutra de um link que nunca existiu.
    const fechada = await anonimo.goto(endereco);
    expect(fechada?.status()).toBe(404);
    await expect(anonimo.getByRole("heading", { level: 1, name: "Link não encontrado" })).toBeVisible();
    await expect(anonimo.getByText("Este link não existe ou não está mais disponível.")).toBeVisible();
    await anonimo.context().close();

    // Esc fecha e devolve o foco a quem abriu. Ao reabrir, não há link.
    await page.keyboard.press("Escape");
    await expect(dialogo).toBeHidden();
    await expect(gatilho).toBeFocused();
    await page.reload();
    await gatilho.click();
    await expect(dialogo.getByRole("button", { name: "Criar link" })).toBeVisible();
    await expect(dialogo.getByRole("textbox")).toHaveCount(0);
  });

  test.describe("no celular", () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test("o diálogo cabe na tela, com o link inteiro ao alcance e alvos de toque de 40 px", async ({
      page,
    }) => {
      await entrar(page);
      await conversaNova(page, NO_CELULAR);

      // No celular o botão é só o ícone, com o mesmo nome para o leitor de tela.
      const gatilho = page.getByRole("button", { name: "Compartilhar" });
      const alvo = (await gatilho.boundingBox())!;
      expect(Math.min(alvo.width, alvo.height)).toBeGreaterThanOrEqual(40);
      await gatilho.tap();

      const dialogo = page.getByRole("dialog", { name: "Compartilhar conversa" });
      await dialogo.getByRole("button", { name: "Criar link" }).tap();
      await expect(dialogo.getByRole("textbox", { name: "Link público" })).toHaveValue(ENDERECO);

      const caixa = (await dialogo.boundingBox())!;
      expect(caixa.x).toBeGreaterThanOrEqual(0);
      expect(caixa.x + caixa.width).toBeLessThanOrEqual(390);
      expect(caixa.y + caixa.height).toBeLessThanOrEqual(844);
      // Nada estoura para o lado: nem a página nem o diálogo ganham rolagem horizontal.
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
      for (const nome of ["Copiar link", "Revogar link", "Fechar"]) {
        const botao = (await dialogo.getByRole("button", { name: nome }).boundingBox())!;
        expect(Math.min(botao.width, botao.height), nome).toBeGreaterThanOrEqual(40);
      }
      expect(await violacoes(page)).toEqual([]);

      // O link não sai do ar por ficar sem uso: o teste o revoga para não deixar nada para trás.
      await dialogo.getByRole("button", { name: "Revogar link" }).tap();
      await dialogo.getByRole("button", { name: "Revogar link" }).tap();
      await expect(dialogo.getByRole("status")).toHaveText("Link revogado. Ele não abre mais.");
    });
  });
});
