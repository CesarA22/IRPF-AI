import { expect, test } from "@playwright/test";
import { entrar, violacoes } from "./apoio.ts";

// As perguntas daqui criam conversas no mock, que é o mesmo para todos os testes. Por isso nenhuma
// fala de "imóvel" nem de "tipos de ativo": são os títulos que os testes da lista procuram.
const PRIMEIRA = "Quais são os cinco dossiês mais complexos?";
const SEGUNDA = "E quais itens estão sem documento?";

test.describe("envio da pergunta", () => {
  test.beforeEach(async ({ page }) => {
    await entrar(page);
  });

  test("Enter abre a conversa, mostra o andamento e traz a resposta; o botão envia a seguinte", async ({
    page,
  }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    const andamento = page.getByRole("status", { name: "Andamento da resposta" });
    const conversa = page.getByRole("main");
    const respostas = conversa.getByRole("article", { name: "Resposta do assistente" });

    await campo.fill(PRIMEIRA);
    await campo.press("Enter");

    // A conversa nasce com endereço próprio, e a pergunta já está nela enquanto a API trabalha.
    await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
    await expect(conversa.getByText(PRIMEIRA)).toBeVisible();
    await expect(andamento).not.toBeEmpty();
    await expect(respostas).toHaveCount(0);
    // Quem estava escrevendo continua com o foco no campo.
    await expect(campo).toBeFocused();
    await expect(campo).toHaveValue("");

    await expect(respostas).toHaveCount(1);
    await expect(andamento).toBeEmpty();
    // A conversa nova entra na barra lateral, marcada como a atual.
    const lista = page.getByRole("navigation", { name: "Conversas" });
    await expect(lista.locator('a[aria-current="page"]')).toHaveAttribute(
      "href",
      new URL(page.url()).pathname,
    );
    expect(await violacoes(page)).toEqual([]);

    await campo.fill(SEGUNDA);
    const enviar = page.getByRole("button", { name: "Enviar pergunta" });
    await enviar.click();
    await expect(conversa.getByText(SEGUNDA)).toBeVisible();
    await expect(enviar).toBeDisabled();
    await expect(andamento).not.toBeEmpty();
    await expect(respostas).toHaveCount(2);
    await expect(andamento).toBeEmpty();

    // Recarregar mostra o que a API guardou: as duas perguntas e as duas respostas.
    await page.reload();
    await expect(conversa.getByText(PRIMEIRA)).toBeVisible();
    await expect(conversa.getByText(SEGUNDA)).toBeVisible();
    await expect(respostas).toHaveCount(2);
  });

  test("com o serviço de IA fora do ar, a pergunta fica na conversa com o motivo", async ({ page }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    await campo.fill("Quais dossiês têm pendência? #llm_indisponivel");
    await campo.press("Enter");

    await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
    const conversa = page.getByRole("main");
    await expect(conversa.getByText(/O serviço de IA está indisponível no momento\./)).toBeVisible();
    await expect(conversa.getByRole("article")).toHaveCount(0);
    await expect(page.getByRole("status", { name: "Andamento da resposta" })).toBeEmpty();
  });
});
