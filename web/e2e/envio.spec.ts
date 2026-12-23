import { expect, test, type Page } from "@playwright/test";
import { entrar, violacoes } from "./apoio.ts";

// As perguntas daqui criam conversas no mock, que é o mesmo para todos os testes. Por isso nenhuma
// fala de "imóvel" nem de "tipos de ativo": são os títulos que os testes da lista procuram.
const PRIMEIRA = "Quais são os cinco dossiês mais complexos?";
const SEGUNDA = "E quais itens estão sem documento?";
const TERCEIRA = "Quais dossiês têm bens no exterior?";
const QUARTA = "E em quantas jurisdições?";

/**
 * Segura o `POST /v1/chat` no navegador até o teste soltar: parar deixa de depender de quanto o
 * mock demora. Devolve a função que solta e deixa os pedidos seguintes passarem.
 */
async function segurarOChat(page: Page): Promise<() => Promise<void>> {
  let abrir = (): void => undefined;
  const porta = new Promise<void>((resolver) => (abrir = resolver));
  await page.route("**/api/v1/chat", async (rota) => {
    await porta;
    // O pedido que a tela cancelou enquanto esperava não tem mais para onde seguir.
    await rota.continue().catch(() => undefined);
  });
  return async () => {
    abrir();
    await page.unroute("**/api/v1/chat");
  };
}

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
    // Enquanto a resposta não chega, o botão é o de parar.
    await expect(page.getByRole("button", { name: "Parar resposta" })).toBeVisible();
    await expect(andamento).not.toBeEmpty();
    await expect(respostas).toHaveCount(2);
    await expect(andamento).toBeEmpty();
    // O botão volta a ser o de enviar, desabilitado, e o foco de quem clicou nele vai para o campo.
    await expect(enviar).toBeDisabled();
    await expect(campo).toBeFocused();

    // Recarregar mostra o que a API guardou: as duas perguntas e as duas respostas.
    await page.reload();
    await expect(conversa.getByText(PRIMEIRA)).toBeVisible();
    await expect(conversa.getByText(SEGUNDA)).toBeVisible();
    await expect(respostas).toHaveCount(2);
  });

  test("parar interrompe o envio e a resposta, e tentar de novo responde no mesmo lugar", async ({
    page,
  }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    const conversa = page.getByRole("main");
    const respostas = conversa.getByRole("article", { name: "Resposta do assistente" });
    const parar = page.getByRole("button", { name: "Parar resposta" });
    const tentar = conversa.getByRole("button", { name: "Tentar de novo" });

    // Na tela inicial: Esc interrompe o primeiro envio, e a pergunta continua no campo.
    let soltar = await segurarOChat(page);
    await campo.fill(TERCEIRA);
    await campo.press("Enter");
    await expect(parar).toBeVisible();
    await campo.press("Escape");
    await expect(page.getByText("O envio foi interrompido. A pergunta continua aqui.")).toBeVisible();
    await expect(campo).toHaveValue(TERCEIRA);
    await expect(page).toHaveURL(/\/$/);
    expect(await violacoes(page)).toEqual([]);
    await soltar();

    await page.getByRole("button", { name: "Enviar pergunta" }).click();
    await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
    await expect(respostas).toHaveCount(1);
    // Quem enviou pelo botão também chega à conversa com o foco no campo.
    await expect(campo).toBeFocused();

    // Na conversa: o botão interrompe, a pergunta fica com o aviso e com a nova tentativa.
    soltar = await segurarOChat(page);
    await campo.fill(QUARTA);
    await campo.press("Enter");
    await parar.click();
    await expect(conversa.getByText("Você interrompeu esta resposta.")).toBeVisible();
    await expect(page.getByRole("status", { name: "Andamento da resposta" })).toBeEmpty();
    await expect(respostas).toHaveCount(1);
    expect(await violacoes(page)).toEqual([]);
    await soltar();

    await tentar.click();
    // O botão some com a nova tentativa: o foco vai para o campo, de onde Esc interrompe.
    await expect(campo).toBeFocused();
    await expect(respostas).toHaveCount(2);
    await expect(tentar).toHaveCount(0);
    await expect(conversa.getByText(QUARTA)).toHaveCount(1);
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
