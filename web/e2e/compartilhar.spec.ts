import { expect, test, type Browser, type Page, type Route } from "@playwright/test";
import { USUARIO_MOCK } from "../mocks/handlers.ts";
import { AGORA } from "../playwright.config.ts";
import { entrar, violacoes } from "./apoio.ts";

// Cada teste cria a própria conversa: o link público da conversa de exemplo é o mesmo para todos os
// usuários do mock, e revogá-lo aqui derrubaria os testes da página pública.
const NO_COMPUTADOR = "Quais dossiês têm rendimentos de aluguel?";
const NO_CELULAR = "Quais dossiês têm previdência privada?";
const CRIACAO_LENTA = "Quais dossiês têm dependentes?";
const REVOGACAO_LENTA = "Quais dossiês têm despesas médicas?";
const CRIACAO_SEM_RESPOSTA = "Quais dossiês têm pensão alimentícia?";
const CRIACAO_QUE_NAO_VALEU = "Quais dossiês têm doações?";
const TECLA_A_MAIS = "Quais dossiês têm imóveis no exterior?";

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

/**
 * Segura no navegador os pedidos de um método, antes de eles saírem para a API, até soltar. Soltos,
 * eles seguem, a menos que o teste diga outra coisa.
 */
async function segurar(
  page: Page,
  metodo: "POST" | "DELETE",
  aoSoltar = (rota: Route) => rota.continue(),
): Promise<() => void> {
  let soltar = () => {};
  const solto = new Promise<void>((resolve) => (soltar = resolve));
  await page.route("**/v1/conversas/*/compartilhar", async (rota) => {
    if (rota.request().method() !== metodo) return rota.continue();
    await solto;
    await aoSoltar(rota);
  });
  return () => soltar();
}

/**
 * Cria o link e fecha o diálogo com o pedido no caminho. O navegador recebe um 502 no lugar da
 * resposta da API, e a revogação que vai em seguida é confirmada. O pedido em si fica com a API.
 */
async function cancelarSemResposta(page: Page): Promise<void> {
  const erro = { error: { code: "api_indisponivel", message: "Sem resposta da API.", request_id: null } };
  const derrubar = await segurar(page, "POST", (rota) => rota.fulfill({ status: 502, json: erro }));
  const dialogo = page.getByRole("dialog", { name: "Compartilhar conversa" });
  await page.getByRole("button", { name: "Compartilhar" }).click();
  await dialogo.getByRole("button", { name: "Criar link" }).click();
  await expect(dialogo.getByRole("button", { name: "Criando link…" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialogo).toBeHidden();
  const revogacao = page.waitForResponse(
    (resposta) => resposta.request().method() === "DELETE" && resposta.url().endsWith("/compartilhar"),
  );
  derrubar();
  expect((await revogacao).status()).toBe(204);
}

/** A API grava o pedido que tinha perdido a resposta: o navegador não participa. Devolve o token. */
async function gravarAtrasada(page: Page, id: string): Promise<string> {
  const { csrf_token } = (await (await page.request.get("/api/v1/sessao")).json()) as { csrf_token: string };
  const resposta = await page.request.post(`/api/v1/conversas/${id}/compartilhar`, {
    headers: { "X-CSRF-Token": csrf_token },
  });
  return ((await resposta.json()) as { token: string }).token;
}

/** O status com que o endereço abre para quem não tem sessão. Só o pedido: a página tem teste próprio. */
async function abreSemSessao(browser: Browser, endereco: string): Promise<number> {
  const contexto = await browser.newContext();
  const resposta = await contexto.request.get(endereco);
  await contexto.close();
  return resposta.status();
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
    // A região do aviso já está na árvore de acessibilidade, vazia: com `display: none` ela só
    // entraria junto com o texto, e o leitor de tela poderia não anunciar. O jsdom não vê isso.
    await expect(dialogo.getByRole("status")).toBeEmpty();
    // A região do app também: a resposta que chega com o diálogo aberto ainda é anunciada.
    await expect(page.getByRole("status").and(page.locator("[aria-live]"))).toBeAttached();
    expect(await violacoes(page)).toEqual([]);
    // Um cartão no centro, e não uma faixa de ponta a ponta.
    const caixa = (await dialogo.boundingBox())!;
    expect(caixa.width).toBeLessThanOrEqual(480);
    expect(caixa.x + caixa.width / 2).toBeCloseTo(page.viewportSize()!.width / 2, 0);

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
    await expect(dialogo.getByRole("button", { name: "Criar link" })).toBeVisible();
    // Um Enter a mais não cria outro link: o foco fica no diálogo, e não no botão de criar.
    await expect(dialogo).toBeFocused();
    await page.keyboard.press("Enter");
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

  test("Esc e Enter em seguida, com o diálogo ainda saindo da tela: nada é criado nem revogado", async ({
    page,
  }) => {
    await entrar(page);
    await conversaNova(page, TECLA_A_MAIS);
    const pedidos: string[] = [];
    page.on("request", (pedido) => {
      if (pedido.method() !== "GET" && pedido.url().endsWith("/compartilhar")) pedidos.push(pedido.method());
    });
    const dialogo = page.getByRole("dialog", { name: "Compartilhar conversa" });
    const abrir = () => page.getByRole("button", { name: "Compartilhar" }).click();
    const animacoes = await page.context().newCDPSession(page);
    await animacoes.send("Animation.enable");
    async function desistirEApertarEnter() {
      // Quase parada, a animação de saída dura o bastante para a tecla chegar no meio dela.
      await animacoes.send("Animation.setPlaybackRate", { playbackRate: 0.01 });
      await page.keyboard.press("Escape");
      await expect(dialogo).toHaveAttribute("data-state", "closed");
      await page.keyboard.press("Enter");
      await animacoes.send("Animation.setPlaybackRate", { playbackRate: 1 });
      await expect(dialogo).toBeHidden();
    }

    await abrir();
    await expect(dialogo.getByRole("button", { name: "Criar link" })).toBeFocused();
    await desistirEApertarEnter();
    expect(pedidos).toEqual([]);
    await abrir();
    await dialogo.getByRole("button", { name: "Criar link" }).click();
    await expect(dialogo.getByRole("status")).toHaveText("Link criado.");

    await dialogo.getByRole("button", { name: "Revogar link" }).click();
    await expect(dialogo.getByRole("button", { name: "Voltar" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(dialogo.getByRole("button", { name: "Revogar link" })).toBeFocused();
    await desistirEApertarEnter();
    expect(pedidos).toEqual(["POST"]);
    await abrir();
    await expect(dialogo.getByRole("textbox", { name: "Link público" })).toHaveValue(ENDERECO);
  });

  test("fechar com a criação ainda no caminho a cancela: o link que nasce depois não fica no ar", async ({
    page,
    browser,
  }) => {
    await entrar(page);
    await conversaNova(page, CRIACAO_LENTA);
    const soltar = await segurar(page, "POST");
    const gatilho = page.getByRole("button", { name: "Compartilhar" });
    const dialogo = page.getByRole("dialog", { name: "Compartilhar conversa" });
    await gatilho.click();
    await dialogo.getByRole("button", { name: "Criar link" }).click();
    await expect(dialogo.getByRole("button", { name: "Criando link…" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialogo).toBeHidden();

    await gatilho.click();
    await expect(dialogo.getByRole("button", { name: "Cancelando…" })).toBeFocused();
    await expect(dialogo.getByRole("button", { name: "Criar link" })).toHaveCount(0);
    expect(await violacoes(page)).toEqual([]);
    const criacao = page.waitForResponse(
      (resposta) => resposta.request().method() === "POST" && resposta.url().endsWith("/compartilhar"),
    );
    soltar();
    const { token } = (await (await criacao).json()) as { token: string };
    await expect(dialogo.getByRole("status")).toHaveText("Criação cancelada. Nenhum link ficou no ar.");
    expect(await abreSemSessao(browser, `/c/${token}`)).toBe(404);

    // O link criado depois é outro, e fica.
    await dialogo.getByRole("button", { name: "Criar link" }).click();
    const link = dialogo.getByRole("textbox", { name: "Link público" });
    await expect(link).toHaveValue(ENDERECO);
    expect(await link.inputValue()).not.toContain(token);
    expect(await abreSemSessao(browser, await link.inputValue())).toBe(200);
  });

  test("a criação cancelada que ficou sem resposta avisa; o link que nasce depois aparece e se revoga", async ({
    page,
    browser,
  }) => {
    await entrar(page);
    const id = await conversaNova(page, CRIACAO_SEM_RESPOSTA);
    const gatilho = page.getByRole("button", { name: "Compartilhar" });
    const dialogo = page.getByRole("dialog", { name: "Compartilhar conversa" });
    const aviso = page.getByText("O link pode estar no ar", { exact: true });
    await cancelarSemResposta(page);
    await expect(aviso).toBeVisible();
    expect(await violacoes(page)).toEqual([]);

    // Revogada e relida, a conversa não tem link. Mesmo assim, nada diz que ele não ficou no ar.
    await gatilho.click();
    await expect(dialogo.getByRole("alert")).toHaveText(
      "Não foi possível confirmar o cancelamento. O link pode estar no ar: se ele aparecer aqui, revogue.",
    );
    await expect(dialogo.getByText("Nenhum link ficou no ar")).toHaveCount(0);
    await expect(dialogo.getByRole("textbox")).toHaveCount(0);
    expect(await violacoes(page)).toEqual([]);

    // A API grava o pedido agora. O link abre para qualquer um, e o diálogo o mostra sozinho.
    const token = await gravarAtrasada(page, id);
    expect(await abreSemSessao(browser, `/c/${token}`)).toBe(200);
    const link = dialogo.getByRole("textbox", { name: "Link público" });
    await expect(link).toHaveValue(ENDERECO, { timeout: 15_000 });
    expect(await link.inputValue()).toContain(token);
    await expect(dialogo.getByRole("alert")).toHaveText(
      "Não foi possível cancelar a criação. O link pode estar no ar.",
    );

    await dialogo.getByRole("button", { name: "Revogar link" }).click();
    await dialogo.getByRole("button", { name: "Revogar link" }).click();
    await expect(dialogo.getByRole("status")).toHaveText("Link revogado. Ele não abre mais.");
    expect(await abreSemSessao(browser, `/c/${token}`)).toBe(404);
    await page.keyboard.press("Escape");
    await expect(dialogo).toBeHidden();
    await expect(aviso).toHaveCount(0);
  });

  test("a criação cancelada que não valeu até o fim do prazo da API deixa de avisar", async ({ page }) => {
    await entrar(page);
    await conversaNova(page, CRIACAO_QUE_NAO_VALEU);
    const aviso = page.getByText("O link pode estar no ar", { exact: true });
    await cancelarSemResposta(page);
    await expect(aviso).toBeVisible();

    // Em tela estreita, o aviso não empurra os outros botões para fora.
    await page.setViewportSize({ width: 320, height: 640 });
    await expect(aviso).toBeVisible();
    const vizinho = (await page.getByRole("banner").getByRole("link").boundingBox())!;
    expect(vizinho.x + vizinho.width).toBeLessThanOrEqual(320);

    // Passam dois minutos, e a leitura seguinte continua sem link: agora dá para afirmar.
    await page.clock.setFixedTime(new Date(Date.parse(AGORA) + 121_000));
    await expect(aviso).toHaveCount(0, { timeout: 15_000 });
    await page.getByRole("button", { name: "Compartilhar" }).click();
    await expect(page.getByRole("dialog").getByRole("status")).toHaveText(
      "Criação cancelada. Nenhum link ficou no ar.",
    );
  });

  test("a revogação ainda no caminho segura as outras: ela não derruba o link criado depois", async ({
    page,
    browser,
  }) => {
    await entrar(page);
    await conversaNova(page, REVOGACAO_LENTA);
    const gatilho = page.getByRole("button", { name: "Compartilhar" });
    const dialogo = page.getByRole("dialog", { name: "Compartilhar conversa" });
    const link = dialogo.getByRole("textbox", { name: "Link público" });
    await gatilho.click();
    await dialogo.getByRole("button", { name: "Criar link" }).click();
    await expect(link).toHaveValue(ENDERECO);
    const antigo = await link.inputValue();

    const soltar = await segurar(page, "DELETE");
    await dialogo.getByRole("button", { name: "Revogar link" }).click();
    await dialogo.getByRole("button", { name: "Revogar link" }).click();
    await expect(dialogo.getByRole("button", { name: "Revogando…" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(dialogo).toBeHidden();
    await gatilho.click();
    // Com o pedido no caminho, o link ainda abre, e o diálogo não diz o contrário.
    await expect(dialogo.getByRole("button", { name: "Revogando…" })).toBeFocused();
    await expect(dialogo.getByRole("button", { name: "Voltar" })).toBeDisabled();
    await expect(dialogo.getByRole("button", { name: "Criar link" })).toHaveCount(0);
    expect(await abreSemSessao(browser, antigo)).toBe(200);
    expect(await violacoes(page)).toEqual([]);

    soltar();
    await expect(dialogo.getByRole("status")).toHaveText("Link revogado. Ele não abre mais.");
    expect(await abreSemSessao(browser, antigo)).toBe(404);
    await dialogo.getByRole("button", { name: "Criar link" }).click();
    await expect(link).toHaveValue(ENDERECO);
    const novo = await link.inputValue();
    expect(novo).not.toBe(antigo);

    // Lida de novo, a conversa tem o link novo, e ele abre.
    await page.reload();
    await gatilho.click();
    await expect(link).toHaveValue(novo);
    expect(await abreSemSessao(browser, novo)).toBe(200);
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
