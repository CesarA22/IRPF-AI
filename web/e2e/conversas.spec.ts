import { expect, test, type Page } from "@playwright/test";
import { ID_DEMO } from "../mocks/dados.ts";
import { abrirConversa, entrar, violacoes } from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas" });
const campo = (page: Page) => page.getByRole("textbox", { name: "Nome da conversa" });

test.describe("renomear a conversa", () => {
  test("pelo teclado: o nome novo vale na lista e na conversa aberta, e continua lá", async ({ page }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    await lista(page).getByRole("link", { name: NOME }).focus();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
    expect(await violacoes(page)).toEqual([]);
    await page.keyboard.press("Enter");
    await expect(campo(page)).toBeFocused();
    expect(await violacoes(page)).toEqual([]);

    await page.keyboard.type("Ativos por titular");
    await page.keyboard.press("Enter");
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeFocused();
    await expect(page.getByRole("heading", { level: 1, name: "Ativos por titular" })).toBeVisible();
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: "Ativos por titular" })).toBeVisible();
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeVisible();
  });

  test("pelo mouse: o botão aparece sob o ponteiro, e clicar em outra conversa grava e abre a outra", async ({
    page,
  }) => {
    await entrar(page);
    const link = lista(page).getByRole("link", { name: NOME });
    const opcoes = lista(page).getByRole("button", { name: `Opções de ${NOME}` });
    await expect(opcoes).toHaveCSS("opacity", "0");
    await link.hover();
    await expect(opcoes).toHaveCSS("opacity", "1");
    await opcoes.click();
    // Com o menu aberto, a linha e o botão dela continuam marcados.
    await page.getByRole("menuitem", { name: "Renomear" }).hover();
    await expect(opcoes).toHaveCSS("opacity", "1");
    await page.getByRole("menuitem", { name: "Renomear" }).click();
    await expect(campo(page)).toBeFocused();

    await page.keyboard.type("Ativos por titular");
    await lista(page).getByRole("link", { name: "Cálculo do imposto devido" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Cálculo do imposto devido" })).toBeVisible();
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeVisible();
  });

  test("a página da conversa que estava a caminho, ainda com o nome de antes, abre com o novo", async ({
    page,
  }) => {
    await entrar(page);
    // A página já foi lida na API quando o nome muda. Só a entrega dela ao navegador atrasa.
    const lida = Promise.withResolvers<string>();
    const soltar = Promise.withResolvers<void>();
    await page.route(
      (url) => url.pathname === `/conversas/${ID_DEMO}`,
      async (rota) => {
        if (rota.request().headers()["next-router-prefetch"]) return rota.continue();
        const resposta = await rota.fetch();
        lida.resolve(await resposta.text());
        await soltar.promise;
        await rota.fulfill({ response: resposta });
      },
    );
    await lista(page).getByRole("link", { name: NOME }).click();
    expect(await lida.promise).toContain(NOME);

    await lista(page)
      .getByRole("button", { name: `Opções de ${NOME}` })
      .click();
    await page.getByRole("menuitem", { name: "Renomear" }).click();
    await expect(campo(page)).toBeFocused();
    await page.keyboard.type("Ativos por titular");
    await page.keyboard.press("Enter");
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeFocused();

    const releitura = page.waitForResponse((r) => r.url().endsWith(`/api/v1/conversas/${ID_DEMO}`));
    soltar.resolve();
    const titulo = page.getByRole("heading", { level: 1 });
    await expect(titulo).toHaveText("Ativos por titular");
    await expect(page.getByRole("article", { name: "Resposta do assistente" })).toBeVisible();
    expect(await (await releitura).json()).toMatchObject({ titulo: "Ativos por titular" });
    await expect(titulo).toHaveText("Ativos por titular");
    await expect(page.getByRole("article", { name: "Resposta do assistente" })).toBeVisible();
  });

  test("a pergunta recusada devolve a conversa ao grupo dela no meio de um nome, e a pessoa segue nele", async ({
    page,
  }) => {
    await entrar(page);
    const gravacoes: string[] = [];
    page.on("request", (pedido) => {
      if (pedido.method() === "PATCH") gravacoes.push(pedido.postData() ?? "");
    });
    const recusar = Promise.withResolvers<void>();
    await page.route("**/api/v1/chat", async (rota) => {
      await recusar.promise;
      await rota.fulfill({ status: 503, json: { error: { code: "servico_indisponivel", message: "x" } } });
    });
    const deOntem = "Ranking de complexidade dos dossiês";
    const grupo = (name: string) => lista(page).getByRole("region", { name });
    await grupo("Ontem").getByRole("link", { name: deOntem }).click();
    await expect(page.getByRole("heading", { level: 1, name: deOntem })).toBeVisible();
    await page.getByRole("textbox", { name: "Pergunta" }).fill("Quais tipos de ativo existem?");
    await page.keyboard.press("Enter");
    await grupo("Hoje").getByRole("link", { name: deOntem }).hover();
    await grupo("Hoje")
      .getByRole("button", { name: `Opções de ${deOntem}` })
      .click();
    await page.getByRole("menuitem", { name: "Renomear" }).click();
    await expect(campo(page)).toBeFocused();
    await page.keyboard.type("Ranking");

    recusar.resolve();
    const naVolta = grupo("Ontem").getByRole("textbox", { name: "Nome da conversa" });
    await expect(naVolta).toBeFocused();
    await page.keyboard.type(" por score");
    await expect(naVolta).toHaveValue("Ranking por score");
    expect(gravacoes).toEqual([]);
    await page.keyboard.press("Enter");
    await expect(grupo("Ontem").getByRole("link", { name: "Ranking por score" })).toBeFocused();
    expect(gravacoes).toEqual(['{"titulo":"Ranking por score"}']);
  });

  test("uma leitura antiga da lista, que chega depois de dois nomes, não traz nenhum de volta", async ({
    page,
  }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    const daLista = (url: URL) => url.pathname === "/api/v1/conversas";
    const renomear = async (de: string, para: string) => {
      await lista(page).getByRole("link", { name: de }).hover();
      await lista(page)
        .getByRole("button", { name: `Opções de ${de}` })
        .click();
      await page.getByRole("menuitem", { name: "Renomear" }).click();
      await expect(campo(page)).toBeFocused();
      await page.keyboard.type(para);
      await page.keyboard.press("Enter");
      await expect(lista(page).getByRole("link", { name: para })).toBeFocused();
    };

    // A API já respondeu a esta leitura. Só a entrega dela ao navegador atrasa.
    const lida = Promise.withResolvers<void>();
    const soltar = Promise.withResolvers<void>();
    await page.route(
      daLista,
      async (rota) => {
        const resposta = await rota.fetch();
        lida.resolve();
        await soltar.promise;
        await rota.fulfill({ response: resposta });
      },
      { times: 1 },
    );
    await renomear("Cálculo do imposto devido", "Imposto de 2026");
    await lida.promise;
    const titulo = page.getByRole("heading", { level: 1 });
    await renomear(NOME, "Alfa");
    await expect(titulo).toHaveText("Alfa");
    await renomear("Alfa", "Beta");
    await expect(titulo).toHaveText("Beta");

    // Depois da antiga, a lista é relida.
    const releitura = page.waitForResponse(
      async (r) => daLista(new URL(r.url())) && (await r.text()).includes("Beta"),
    );
    soltar.resolve();
    await releitura;
    for (const nome of ["Beta", "Imposto de 2026"])
      await expect(lista(page).getByRole("link", { name: nome })).toBeVisible();
    await expect(titulo).toHaveText("Beta");
  });
});

test.describe("no celular", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("o botão de opções está sempre à vista, e o Esc no campo não fecha o menu lateral", async ({
    page,
  }) => {
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    const gaveta = page.getByRole("dialog", { name: "Menu" });
    const opcoes = gaveta.getByRole("button", { name: `Opções de ${NOME}` });
    await expect(opcoes).toHaveCSS("opacity", "1");
    await opcoes.tap();
    await page.getByRole("menuitem", { name: "Renomear" }).tap();
    await expect(campo(page)).toBeFocused();
    // Menos que isso, e o iOS aproxima a tela ao focar o campo.
    await expect(campo(page)).toHaveCSS("font-size", "16px");
    expect(await violacoes(page)).toEqual([]);

    await page.keyboard.type("Outro nome");
    await page.keyboard.press("Escape");
    await expect(gaveta.getByRole("link", { name: NOME })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(gaveta).toBeHidden();
  });

  /** Com o menu lateral aberto, põe o campo no lugar do nome da conversa. */
  async function abrirCampo(page: Page, nome = NOME) {
    await page.getByRole("button", { name: `Opções de ${nome}` }).tap();
    await page.getByRole("menuitem", { name: "Renomear" }).tap();
    await expect(campo(page)).toBeFocused();
  }
  const gravados = (page: Page) => {
    const nomes: string[] = [];
    page.on("request", (pedido) => {
      if (pedido.method() === "PATCH") nomes.push((pedido.postDataJSON() as { titulo: string }).titulo);
    });
    return nomes;
  };

  test("fechar e reabrir o menu com o nome sendo gravado não deixa um pedido passar na frente do outro", async ({
    page,
  }) => {
    await entrar(page);
    const nomes = gravados(page);
    const soltar = Promise.withResolvers<void>();
    await page.route("**/api/v1/conversas/*", async (rota) => {
      if (rota.request().method() === "PATCH") await soltar.promise;
      await rota.continue();
    });
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await abrirCampo(page);
    await page.keyboard.type("Nome A");
    await page.keyboard.press("Enter");
    await expect(campo(page)).toHaveAttribute("readonly");
    const gaveta = page.getByRole("dialog", { name: "Menu" });
    await gaveta.getByRole("button", { name: "Fechar menu" }).tap();
    await expect(gaveta).toBeHidden();

    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await expect(campo(page)).toHaveValue("Nome A");
    await expect(campo(page)).toHaveAttribute("readonly");
    await campo(page).tap();
    await page.keyboard.type("Nome B");
    await page.keyboard.press("Enter");
    await expect(campo(page)).toHaveValue("Nome A");

    soltar.resolve();
    await abrirCampo(page, "Nome A");
    await page.keyboard.type("Nome B");
    await page.keyboard.press("Enter");
    await expect(gaveta.getByRole("link", { name: "Nome B" })).toBeFocused();
    expect(nomes).toEqual(["Nome A", "Nome B"]);
    const daApi = await page.request.get(`/api/v1/conversas/${ID_DEMO}`);
    expect(await daApi.json()).toMatchObject({ titulo: "Nome B", titulo_origem: "manual" });
  });

  test("a falha que chega com o menu fechado deixa sinal, e o texto espera a pessoa", async ({ page }) => {
    await entrar(page);
    const nomes = gravados(page);
    const falhar = Promise.withResolvers<void>();
    let fora = true;
    await page.route("**/api/v1/conversas/*", async (rota) => {
      if (rota.request().method() !== "PATCH" || !fora) return rota.continue();
      await falhar.promise;
      await rota.fulfill({ status: 503, json: { error: { code: "indisponivel", message: "x" } } });
    });
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await abrirCampo(page);
    await page.keyboard.type("Ativos por titular");
    const gaveta = page.getByRole("dialog", { name: "Menu" });
    await gaveta.getByRole("link", { name: "Cálculo do imposto devido" }).tap();
    await expect(page.getByRole("heading", { level: 1, name: "Cálculo do imposto devido" })).toBeVisible();
    await expect(gaveta).toBeHidden();
    await expect(page.getByRole("button", { name: "Abrir menu", exact: true })).toBeVisible();

    falhar.resolve();
    const comSinal = page.getByRole("button", { name: "Abrir menu: há um nome sem confirmação" });
    await expect(comSinal).toBeVisible();
    expect(await violacoes(page)).toEqual([]);
    await comSinal.tap();
    await expect(campo(page)).toHaveValue("Ativos por titular");
    await expect(gaveta.getByRole("alert")).toHaveText("Não foi possível confirmar o novo nome.");
    expect(await violacoes(page)).toEqual([]);
    expect(nomes).toHaveLength(1);

    fora = false;
    await gaveta.getByRole("button", { name: "Tentar de novo" }).tap();
    await expect(gaveta.getByRole("link", { name: "Ativos por titular" })).toBeVisible();
    await expect(comSinal).toHaveCount(0);
    expect(nomes).toHaveLength(2);
  });
});
