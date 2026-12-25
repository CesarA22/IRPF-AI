import { expect, test } from "@playwright/test";

/** As conversas que o teste criou, pelo id que o app manda no pedido. */
const criadas = new Set<string>();

test.beforeEach(async ({ page }) => {
  page.on("request", (pedido) => {
    if (pedido.method() !== "POST" || new URL(pedido.url()).pathname !== "/api/v1/chat") return;
    criadas.add((pedido.postDataJSON() as { conversation_id: string }).conversation_id);
  });
  // Pela API, e não pelo formulário: a senha não passa pela página, nem pelo relatório de uma falha.
  const login = await page.request.post("/api/v1/sessao", {
    data: { usuario: process.env.APP_USER, senha: process.env.APP_PASSWORD },
  });
  expect(login.status()).toBe(200);
});

// Vale também para o teste que falha: development não fica com conversa nem sessão dele.
test.afterEach(async ({ page }) => {
  const { csrf_token } = (await (await page.request.get("/api/v1/sessao")).json()) as { csrf_token: string };
  const headers = { "X-CSRF-Token": csrf_token };
  for (const id of criadas) {
    expect((await page.request.delete(`/api/v1/conversas/${id}`, { headers })).status()).toBe(200);
    expect((await page.request.get(`/api/v1/conversas/${id}`)).status()).toBe(404);
  }
  expect((await page.request.delete("/api/v1/sessao", { headers })).status()).toBe(204);
});

test("a pergunta é respondida com tabela e fontes, e a resposta é a que a API guardou", async ({ page }) => {
  await page.goto("/");
  const campo = page.getByRole("textbox", { name: "Pergunta" });
  await campo.fill("Quais tipos de ativo existem e quais contribuintes os usam?");
  await campo.press("Enter");

  await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
  const resposta = page.getByRole("article", { name: "Resposta do assistente" });
  await expect(resposta).toBeVisible({ timeout: 60_000 });
  await expect(resposta.getByRole("table")).toBeVisible();

  // O marcador abre o painel na fonte dele.
  const marcador = resposta.getByRole("button", { name: /^Fonte 1: / }).first();
  const nome = (await marcador.getAttribute("aria-label"))!.replace(/^Fonte 1: [^,]+, /, "");
  await marcador.click();
  const fonte = page
    .getByRole("complementary", { name: "Fontes da resposta" })
    .locator('[aria-current="true"]');
  await expect(fonte.getByRole("heading")).toHaveText(nome);

  const lista = page.getByRole("navigation", { name: "Conversas" });
  await expect(lista.locator('[aria-current="page"]')).toHaveCount(1);

  const mostrada = await resposta.innerText();
  await page.reload();
  await expect(resposta).toBeVisible();
  expect(await resposta.innerText()).toBe(mostrada);
});
