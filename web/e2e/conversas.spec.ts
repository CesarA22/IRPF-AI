import { expect, test, type Page } from "@playwright/test";
import { conversasDeExemplo, ID_DEMO } from "../mocks/dados.ts";
import { AGORA } from "../playwright.config.ts";
import { abrirConversa, entrar, quemDiz, segurarRespostas, violacoes } from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const FALHOU = "Não foi possível confirmar o novo nome.";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas" });
const campo = (page: Page) => page.getByRole("textbox", { name: "Nome da conversa" });
const titulo = (page: Page) => page.getByRole("heading", { level: 1 });

/** Os pedidos da página da conversa de exemplo, e os da lista. */
const daPagina = (url: URL) => url.pathname === `/conversas/${ID_DEMO}`;
const daLista = (url: URL) => url.pathname === "/api/v1/conversas";

/** Pelo menu da linha: abre o campo com o nome e escreve outro, sem gravar. */
async function escreverNome(page: Page, de: string, para: string): Promise<void> {
  await lista(page).getByRole("link", { name: de }).hover();
  await lista(page)
    .getByRole("button", { name: `Opções de ${de}` })
    .click();
  await page.getByRole("menuitem", { name: "Renomear" }).click();
  await expect(campo(page)).toBeFocused();
  await page.keyboard.type(para);
}

async function renomear(page: Page, de: string, para: string): Promise<void> {
  await escreverNome(page, de, para);
  await page.keyboard.press("Enter");
}

/** Os nomes que a página pediu para gravar, na ordem. */
function gravados(page: Page): string[] {
  const nomes: string[] = [];
  page.on("request", (pedido) => {
    if (pedido.method() === "PATCH") nomes.push((pedido.postDataJSON() as { titulo: string }).titulo);
  });
  return nomes;
}

/** A API recusa os nomes, só quando o teste mandar. `nomes`: os que chegaram a ela. */
async function recusarNomes(page: Page) {
  const nomes: string[] = [];
  const recusa = Promise.withResolvers<void>();
  let fora = true;
  await page.route("**/api/v1/conversas/*", async (rota) => {
    if (rota.request().method() !== "PATCH") return rota.continue();
    nomes.push((rota.request().postDataJSON() as { titulo: string }).titulo);
    if (!fora) return rota.continue();
    await recusa.promise;
    await rota.fulfill({ status: 503, json: { error: { code: "indisponivel", message: "x" } } });
  });
  return { nomes, recusar: () => recusa.resolve(), voltar: () => void (fora = false) };
}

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
    const pagina = await segurarRespostas(page, daPagina);
    await lista(page).getByRole("link", { name: NOME }).click();
    expect(await pagina.lida).toContain(NOME);
    await renomear(page, NOME, "Ativos por titular");
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeFocused();

    const releitura = page.waitForResponse((r) => r.url().endsWith(`/api/v1/conversas/${ID_DEMO}`));
    pagina.soltar();
    await expect(titulo(page)).toHaveText("Ativos por titular");
    await expect(page.getByRole("article", { name: "Resposta do assistente" })).toBeVisible();
    expect(await (await releitura).json()).toMatchObject({ titulo: "Ativos por titular" });
    await expect(titulo(page)).toHaveText("Ativos por titular");
    await expect(page.getByRole("article", { name: "Resposta do assistente" })).toBeVisible();
  });

  test("a falha que chega com um diálogo por cima da lista é dita uma vez, pela região de avisos", async ({
    page,
  }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    const { recusar } = await recusarNomes(page);
    const ditaPor = await quemDiz(page, FALHOU);
    await lista(page)
      .getByRole("button", { name: `Opções de ${NOME}` })
      .click();
    await page.getByRole("menuitem", { name: "Renomear" }).click();
    await expect(campo(page)).toBeFocused();
    await page.keyboard.type("Ativos por titular");
    await page.keyboard.press("Enter");
    await page.getByRole("button", { name: "Compartilhar" }).click();
    await expect(page.getByRole("dialog", { name: "Compartilhar conversa" })).toBeVisible();
    recusar();
    await expect.poll(ditaPor).toEqual(["status"]);
  });

  test("o nome gravado sem a resposta chegar aparece nas duas, mesmo que a página antiga chegue antes da lista", async ({
    page,
  }) => {
    await entrar(page);
    const pagina = await segurarRespostas(page, daPagina);
    await lista(page).getByRole("link", { name: NOME }).click();
    expect(await pagina.lida).toContain(NOME);
    // A API grava, mas a resposta se perde, e a releitura da lista demora.
    const releitura = await segurarRespostas(page, daLista);
    await page.route(`**/api/v1/conversas/${ID_DEMO}`, async (rota) => {
      if (rota.request().method() !== "PATCH") return rota.continue();
      await rota.fetch();
      await rota.abort();
    });
    await renomear(page, NOME, "Ativos por titular");
    await expect(lista(page).getByText(FALHOU)).toBeVisible();
    await lista(page).getByRole("button", { name: "Desistir" }).click();
    await expect(lista(page).getByRole("link", { name: NOME })).toBeVisible();

    pagina.soltar();
    await expect(titulo(page)).toHaveText("Ativos por titular");
    expect(await releitura.lida).toContain("Ativos por titular");
    releitura.soltar();
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeVisible();
    await expect(titulo(page)).toHaveText("Ativos por titular");
  });

  test("a conversa nova que abre no meio de um nome não tira a pessoa do campo; o atalho dela, sim", async ({
    page,
  }) => {
    await entrar(page);
    const pagina = await segurarRespostas(page, (url) => /^\/conversas\/[0-9a-f]{32}$/.test(url.pathname));
    const pergunta = page.getByRole("textbox", { name: "Pergunta" });
    await pergunta.fill("Quais dossiês têm imóvel rural?");
    await pergunta.press("Enter");
    await pagina.lida;
    await escreverNome(page, NOME, "Ativos");
    pagina.soltar();
    await expect(page.getByRole("article", { name: "Resposta do assistente" })).toBeVisible();
    await expect(campo(page)).toBeFocused();
    await page.keyboard.type(" por titular");
    await page.keyboard.press("Enter");
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeFocused();

    // Ir para outra conversa é sair do campo: o nome é gravado, e o foco vai para a pergunta.
    await escreverNome(page, "Ativos por titular", "Ativos de cada titular");
    await page.keyboard.press("Control+Shift+O");
    await expect(titulo(page)).toContainText("O que você quer verificar?");
    await expect(pergunta).toBeFocused();
    await expect(lista(page).getByRole("link", { name: "Ativos de cada titular" })).toBeVisible();
  });

  test("uma leitura antiga da lista, que chega depois de dois nomes, não traz nenhum de volta", async ({
    page,
  }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    // A API já respondeu a esta leitura. Só a entrega dela ao navegador atrasa.
    const antiga = await segurarRespostas(page, daLista);
    await renomear(page, "Cálculo do imposto devido", "Imposto de 2026");
    await antiga.lida;
    await renomear(page, NOME, "Alfa");
    await expect(titulo(page)).toHaveText("Alfa");
    await renomear(page, "Alfa", "Beta");
    await expect(titulo(page)).toHaveText("Beta");

    // Depois da antiga, a lista é relida.
    const releitura = page.waitForResponse(
      async (r) => daLista(new URL(r.url())) && (await r.text()).includes("Beta"),
    );
    antiga.soltar();
    await releitura;
    for (const nome of ["Beta", "Imposto de 2026"])
      await expect(lista(page).getByRole("link", { name: nome })).toBeVisible();
    await expect(titulo(page)).toHaveText("Beta");
  });
});

test("no menu da conversa, as teclas valem desde que ele abre", async ({ page }) => {
  await entrar(page);
  const opcoes = lista(page).getByRole("button", { name: `Opções de ${NOME}` });
  /** Uma atrás da outra, sem esperar pela tela nem por cada uma. */
  const teclar = async (...teclas: string[]) => {
    await opcoes.focus();
    await Promise.all(teclas.map((tecla) => page.keyboard.press(tecla)));
  };
  for (let vez = 0; vez < 10; vez += 1) {
    await teclar("Enter", "End", "Enter");
    await expect(page.getByRole("alertdialog", { name: "Excluir a conversa?" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(opcoes).toBeFocused();
  }
  for (let vez = 0; vez < 10; vez += 1) {
    await teclar("Enter", "End", "Home", "Enter");
    await expect(campo(page)).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(campo(page)).toHaveCount(0);
  }
});

test("no menu da conversa, a letra vale na hora, e a tecla que vem depois dela vence", async ({ page }) => {
  await entrar(page);
  const opcoes = lista(page).getByRole("button", { name: `Opções de ${NOME}` });
  for (const [teclas, nome] of [
    [["e"], "Excluir"],
    [["e", "Home"], "Renomear"],
    [["e", "PageUp"], "Renomear"],
    [["End", "r", "End"], "Excluir"],
    [["End", "r", "PageDown"], "Excluir"],
  ] as const) {
    await opcoes.focus();
    await Promise.all(["Enter", ...teclas].map((tecla) => page.keyboard.press(tecla)));
    // Com o que alguma tecla tivesse deixado para depois já feito.
    await page.evaluate(() => new Promise((feito) => setTimeout(feito, 100)));
    await expect(page.getByRole("menuitem", { name: nome })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(opcoes).toBeFocused();
  }
  await Promise.all(["Enter", "e", "Enter"].map((tecla) => page.keyboard.press(tecla)));
  await expect(page.getByRole("alertdialog", { name: "Excluir a conversa?" })).toBeVisible();
});

test.describe("a conversa muda de grupo com a pessoa na linha dela", () => {
  const DE_ONTEM = "Ranking de complexidade dos dossiês";
  const grupo = (page: Page, name: "Hoje" | "Ontem") => lista(page).getByRole("region", { name });
  const opcoes = (page: Page) => page.getByRole("button", { name: `Opções de ${DE_ONTEM}` });

  /**
   * Abre uma conversa de ontem, com uma pergunta escrita. Enviada, a pergunta leva a conversa para "Hoje".
   * A API a recusa quando o teste mandar, e a conversa volta. `nomes`: os que chegaram à API.
   */
  async function comPerguntaEscrita(page: Page) {
    const nomes: unknown[] = [];
    page.on("request", (pedido) => {
      if (pedido.method() === "PATCH") nomes.push(pedido.postDataJSON());
    });
    const recusada = Promise.withResolvers<void>();
    await page.route("**/api/v1/chat", async (rota) => {
      await recusada.promise;
      await rota.fulfill({ status: 503, json: { error: { code: "servico_indisponivel", message: "x" } } });
    });
    await grupo(page, "Ontem").getByRole("link", { name: DE_ONTEM }).click();
    await expect(page.getByRole("heading", { level: 1, name: DE_ONTEM })).toBeVisible();
    // A gaveta aberta esconde do leitor de tela a página que está atrás dela.
    const pergunta = page.getByRole("textbox", { name: "Pergunta", includeHidden: true });
    await pergunta.fill("Quais tipos de ativo existem?");
    // Sem passar pelo teclado, para o foco continuar onde a pessoa está.
    const enviar = () => pergunta.evaluate((campo: HTMLTextAreaElement) => campo.form!.requestSubmit());
    return { nomes, enviar, recusar: () => recusada.resolve() };
  }

  /** Abre o nome e seleciona o fim dele, de trás para a frente. */
  async function escreverNome(page: Page) {
    await opcoes(page).click();
    await page.getByRole("menuitem", { name: "Renomear" }).click();
    await expect(campo(page)).toBeFocused();
    await page.keyboard.type("Ranking dos casos");
    for (let n = 0; n < 4; n += 1) await page.keyboard.press("Shift+ArrowLeft");
  }

  /** A seleção é a mesma e cresce para o mesmo lado. Só o Enter grava. */
  async function terminarNome(page: Page, nomes: unknown[]) {
    await page.keyboard.press("Shift+ArrowLeft");
    await page.keyboard.type("dossiês");
    await expect(grupo(page, "Ontem").getByRole("textbox")).toHaveValue("Ranking dos dossiês");
    expect(nomes).toEqual([]);
    await page.keyboard.press("Enter");
    await expect(grupo(page, "Ontem").getByRole("link", { name: "Ranking dos dossiês" })).toBeFocused();
    expect(nomes).toEqual([{ titulo: "Ranking dos dossiês" }]);
  }

  test("no meio de um nome, a pessoa segue nele, com a mesma seleção", async ({ page }) => {
    await entrar(page);
    const { nomes, enviar, recusar } = await comPerguntaEscrita(page);
    await enviar();
    await expect(grupo(page, "Hoje").getByRole("link", { name: DE_ONTEM })).toBeVisible();
    await expect(opcoes(page)).toHaveCount(1);
    await escreverNome(page);

    recusar();
    await expect(grupo(page, "Ontem").getByRole("textbox")).toBeFocused();
    await terminarNome(page, nomes);
  });

  for (const { saindo, busca, celular } of [
    { saindo: "a linha" },
    { saindo: "o grupo inteiro", busca: "ranking" },
    { saindo: "a linha da gaveta, no celular,", celular: true },
  ]) {
    test(`de volta com ${saindo} ainda saindo, ela retoma a linha que tinha`, async ({ page }) => {
      const abrirMenu = () => page.getByRole("button", { name: "Abrir menu" }).click();
      if (celular) await page.setViewportSize({ width: 390, height: 844 });
      // Com os quadros parados, nada do que sai da lista termina de sair.
      await page.addInitScript(() => {
        const pedir = window.requestAnimationFrame.bind(window);
        const espera: FrameRequestCallback[] = [];
        let parados = false;
        window.requestAnimationFrame = (quadro) => (parados ? espera.push(quadro) : pedir(quadro));
        window.addEventListener("quadros", (evento) => {
          parados = (evento as CustomEvent<boolean>).detail;
          if (!parados) for (const quadro of espera.splice(0)) pedir(quadro);
        });
      });
      const parar = (sim: boolean) =>
        page.evaluate((detail) => window.dispatchEvent(new CustomEvent("quadros", { detail })), sim);

      await entrar(page);
      if (celular) await abrirMenu();
      const { nomes, enviar, recusar } = await comPerguntaEscrita(page);
      if (celular) await abrirMenu();
      if (busca) {
        await page.keyboard.press("Control+k");
        await page.keyboard.type(busca);
        await expect(lista(page).getByRole("link")).toHaveCount(1);
      }
      await escreverNome(page);
      await campo(page).evaluate((no) => no.closest("li")!.setAttribute("data-primeira", ""));

      await parar(true);
      await enviar();
      await expect(grupo(page, "Hoje").getByRole("textbox")).toBeFocused();
      recusar();
      await expect(page.locator("[data-primeira] input")).toBeFocused();
      await parar(false);
      await terminarNome(page, nomes);
    });
  }

  /**
   * Na gaveta aberta, o nome está a caminho da API quando a pergunta leva a conversa para "Hoje", e ele é
   * recusado. A lista relida em seguida a devolve para "Ontem", em outra linha, e daí em diante nada mais
   * muda. Devolve quem disse a falha até esse ponto.
   */
  async function recusarNaGaveta(page: Page): Promise<string[]> {
    const abrirMenu = () => page.getByRole("button", { name: "Abrir menu" }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    await entrar(page);
    await abrirMenu();
    const { enviar } = await comPerguntaEscrita(page);
    const { recusar } = await recusarNomes(page);
    const ditaPor = await quemDiz(page, FALHOU);
    await abrirMenu();
    await escreverNome(page);
    await page.keyboard.press("Enter");
    await expect(campo(page)).toHaveAttribute("readonly");
    await enviar();
    await expect(grupo(page, "Hoje").getByRole("textbox")).toBeFocused();
    await expect(campo(page)).toHaveCount(1);
    recusar();
    await expect(grupo(page, "Ontem").getByRole("textbox")).toBeFocused();
    await expect(campo(page)).toHaveCount(1);
    return ditaPor();
  }

  test("na gaveta, a falha do nome que estava a caminho aparece sob o campo, no grupo a que a conversa voltou", async ({
    page,
  }) => {
    await recusarNaGaveta(page);
    await expect(campo(page)).toHaveValue("Ranking dos casos");
    await expect(campo(page)).toHaveAccessibleDescription(FALHOU);
    await expect(page.getByRole("dialog", { name: "Menu" }).getByText(FALHOU)).toBeVisible();
  });

  test("na gaveta, a falha do nome é dita uma vez só, também com a conversa de volta ao grupo de antes", async ({
    page,
  }) => {
    expect(await recusarNaGaveta(page)).toHaveLength(1);
  });

  test("com o menu aberto, ele fecha, e o foco vai para o botão de opções dela", async ({ page }) => {
    await entrar(page);
    const { enviar, recusar } = await comPerguntaEscrita(page);
    await enviar();
    await expect(grupo(page, "Hoje").getByRole("link", { name: DE_ONTEM })).toBeVisible();
    await expect(opcoes(page)).toHaveCount(1);
    await opcoes(page).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();

    recusar();
    await expect(page.getByRole("menu")).toHaveCount(0);
    const deLa = grupo(page, "Ontem").getByRole("button", { name: `Opções de ${DE_ONTEM}` });
    await expect(deLa).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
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
    const { nomes, recusar, voltar } = await recusarNomes(page);
    const ditaPor = await quemDiz(page, FALHOU);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await abrirCampo(page);
    await page.keyboard.type("Ativos por titular");
    const gaveta = page.getByRole("dialog", { name: "Menu" });
    await gaveta.getByRole("link", { name: "Cálculo do imposto devido" }).tap();
    await expect(page.getByRole("heading", { level: 1, name: "Cálculo do imposto devido" })).toBeVisible();
    await expect(gaveta).toBeHidden();
    await expect(page.getByRole("button", { name: "Abrir menu", exact: true })).toBeVisible();

    recusar();
    const comSinal = page.getByRole("button", { name: "Abrir menu: há um nome sem confirmação" });
    await expect(comSinal).toBeVisible();
    await expect.poll(ditaPor).toEqual(["status"]);
    expect(await violacoes(page)).toEqual([]);
    await comSinal.tap();
    await expect(campo(page)).toHaveValue("Ativos por titular");
    await expect(campo(page)).toHaveAccessibleDescription(FALHOU);
    expect(await violacoes(page)).toEqual([]);
    expect(nomes).toHaveLength(1);

    voltar();
    await gaveta.getByRole("button", { name: "Tentar de novo" }).tap();
    await expect(gaveta.getByRole("link", { name: "Ativos por titular" })).toBeVisible();
    await expect(comSinal).toHaveCount(0);
    expect(nomes).toHaveLength(2);
  });

  test("a falha que chega com o menu ainda fechando é dita uma vez, na página inteira", async ({ page }) => {
    // Quem recusa o nome é a própria página, no instante em que o menu começa a fechar.
    await page.addInitScript(() => {
      const buscar = window.fetch.bind(window);
      window.fetch = async (pedido, opcoes) => {
        if (opcoes?.method !== "PATCH") return buscar(pedido, opcoes);
        await new Promise<void>((resolver) => {
          new MutationObserver((_, observador) => {
            if (document.querySelector('[role="dialog"][data-state="closed"]') === null) return;
            observador.disconnect();
            resolver();
          }).observe(document, { subtree: true, attributeFilter: ["data-state"] });
        });
        return Response.json({ error: { code: "indisponivel", message: "x" } }, { status: 503 });
      };
    });
    await entrar(page);
    const ditaPor = await quemDiz(page, FALHOU);
    /** O texto sob o campo entrou no menu que estava fechando. */
    const entrouNaSaida = await page.evaluateHandle((texto) => {
      const visto = { valor: false };
      new MutationObserver(() => {
        const fechando = document.querySelector('[data-state="closed"] nav');
        visto.valor ||= fechando?.textContent.includes(texto) ?? false;
      }).observe(document.body, { childList: true, subtree: true });
      return visto;
    }, FALHOU);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await abrirCampo(page);
    await page.keyboard.type("Ativos por titular");
    await page.getByRole("link", { name: "Cálculo do imposto devido" }).tap();
    const menu = page.getByRole("dialog", { name: "Menu" });
    await expect(menu).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 1, name: "Cálculo do imposto devido" })).toBeVisible();
    expect(await entrouNaSaida.jsonValue()).toEqual({ valor: true });
    // Durante a saída e depois dela.
    expect(await ditaPor()).toEqual(["status"]);

    await page.getByRole("button", { name: "Abrir menu: há um nome sem confirmação" }).tap();
    await expect(campo(page)).toHaveValue("Ativos por titular");
    await expect(menu.getByText(FALHOU)).toBeVisible();
  });
});

test.describe("na janela estreita, com o mouse", () => {
  const ESTREITA = { width: 800, height: 720 };
  test.use({ viewport: ESTREITA });
  const menu = (page: Page) => page.getByRole("dialog", { name: "Menu" });
  const abrirMenu = (page: Page) => page.getByRole("button", { name: "Abrir menu" }).click();

  for (const [como, sair] of [
    ["clicar fora do menu", (page: Page) => page.mouse.click(700, 400)],
    ["o atalho de nova conversa", (page: Page) => page.keyboard.press("Control+Shift+O")],
  ] as const) {
    test(`${como} fecha o menu e grava o nome que estava no campo`, async ({ page }) => {
      await entrar(page);
      const nomes = gravados(page);
      await abrirMenu(page);
      await escreverNome(page, NOME, "Ativos por titular");
      await sair(page);
      await expect(menu(page)).toHaveCount(0);
      await abrirMenu(page);
      await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeVisible();
      expect(nomes).toEqual(["Ativos por titular"]);
    });
  }

  test("a janela que muda de largura no meio do nome não o grava, e o texto passa de uma lista à outra", async ({
    page,
  }) => {
    await entrar(page);
    const nomes = gravados(page);
    await abrirMenu(page);
    await escreverNome(page, NOME, "Ativos por");
    await page.setViewportSize({ width: 1280, height: 720 });
    await expect(menu(page)).toHaveCount(0);
    await expect(campo(page)).toHaveValue("Ativos por");
    await campo(page).press("End");
    await page.keyboard.type(" titular");
    await page.setViewportSize(ESTREITA);
    await abrirMenu(page);
    await expect(campo(page)).toHaveValue("Ativos por titular");
    expect(nomes).toEqual([]);
    await campo(page).press("Enter");
    await expect(lista(page).getByRole("link", { name: "Ativos por titular" })).toBeVisible();
    expect(nomes).toEqual(["Ativos por titular"]);
  });
});

test("a página de conversas que falhou na barra e veio pela gaveta não deixa a falha na barra", async ({
  page,
}) => {
  const NAO_VEIO = "Não foi possível carregar as mais antigas.";
  const modelo = conversasDeExemplo(new Date(AGORA))[0]!;
  const conversas = Array.from({ length: 65 }, (_, n) => ({
    ...modelo,
    id: n.toString(16).padStart(32, "0"),
    titulo: `Conversa ${n + 1}`,
  }));
  await entrar(page);
  // Três páginas. A segunda falha no pedido e na repetição automática dele.
  let falhas = 2;
  await page.route(
    (url) => url.pathname === "/api/v1/conversas",
    (rota) => {
      const inicio = Number(new URL(rota.request().url()).searchParams.get("cursor") ?? 0);
      if (inicio > 0 && falhas-- > 0) return rota.fulfill({ status: 503, json: {} });
      const fim = inicio + 30;
      const proximo_cursor = fim < conversas.length ? String(fim) : null;
      return rota.fulfill({ json: { itens: conversas.slice(inicio, fim), proximo_cursor } });
    },
  );
  const larga = { width: 1330, height: 800 };
  await page.setViewportSize(larga);
  await page.reload();
  const ditaPor = await quemDiz(page, NAO_VEIO);
  const maisAntigas = lista(page).getByRole("button", { name: "Mostrar mais antigas" });
  await maisAntigas.click();
  await expect(maisAntigas).toHaveAccessibleDescription(NAO_VEIO);

  await page.setViewportSize({ ...larga, width: 800 });
  await page.getByRole("button", { name: "Abrir menu" }).click();
  await expect(maisAntigas).toHaveAccessibleDescription(NAO_VEIO);
  await maisAntigas.click();
  await expect(lista(page).getByRole("link")).toHaveCount(60);

  await page.setViewportSize(larga);
  await expect(page.getByRole("dialog", { name: "Menu" })).toHaveCount(0);
  await expect(lista(page).getByRole("link")).toHaveCount(60);
  await expect(maisAntigas).toHaveAccessibleDescription("");
  await expect(lista(page).getByText(NAO_VEIO)).toHaveCount(0);
  expect(await ditaPor()).toEqual(["status"]);
});
