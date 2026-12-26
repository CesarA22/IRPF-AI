import { expect, test, type Page } from "@playwright/test";
import { ID_DEMO } from "../mocks/dados.ts";
import {
  abreSemSessao,
  abrirConversa,
  criarLink,
  entrar,
  quemDiz,
  segurarRespostas,
  violacoes,
} from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas" });
const linkDe = (page: Page, nome = NOME) => lista(page).getByRole("link", { name: nome });
const dialogo = (page: Page) => page.getByRole("alertdialog", { name: "Excluir a conversa?" });
const aviso = (page: Page) => page.getByRole("group", { name: "Conversa excluída." });
const titulo = (page: Page) => page.getByRole("heading", { level: 1 });

const confirmar = (page: Page) => dialogo(page).getByRole("button", { name: "Excluir conversa" });

async function pedirParaExcluir(page: Page, nome = NOME) {
  await linkDe(page, nome).hover();
  await lista(page)
    .getByRole("button", { name: `Opções de ${nome}` })
    .click();
  await page.getByRole("menuitem", { name: "Excluir" }).click();
}
/** Exclui pelo mouse e espera a confirmação sair. */
async function excluir(page: Page, nome = NOME) {
  await pedirParaExcluir(page, nome);
  await confirmar(page).click();
  await expect(dialogo(page)).toBeHidden();
}
/** Quanto o próximo aviso fica na página, medido nela: a máquina lenta atrasa o teste, e não esta conta. */
const tempoDoAviso = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<number>((terminar) => {
        let desde: number | null = null;
        new MutationObserver((_, observador) => {
          if (document.querySelector("[data-aviso]")) desde ??= performance.now();
          else if (desde !== null) {
            observador.disconnect();
            terminar(performance.now() - desde);
          }
        }).observe(document.body, { childList: true, subtree: true });
      }),
  );

test.describe("excluir a conversa", () => {
  test("pelo teclado: o link público cai com ela, e desfazer devolve os dois", async ({ page, browser }) => {
    await entrar(page);
    const publico = `/c/${await criarLink(page, ID_DEMO)}`;
    await abrirConversa(page, ID_DEMO);
    const endereco = page.url();
    await linkDe(page).focus();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
    await page.keyboard.press("End");
    await expect(page.getByRole("menuitem", { name: "Excluir" })).toBeFocused();
    expect(await violacoes(page)).toEqual([]);

    await page.keyboard.press("Enter");
    await expect(dialogo(page).getByRole("button", { name: "Voltar" })).toBeFocused();
    await expect(dialogo(page)).toHaveAccessibleDescription(/e o link público dela deixa de abrir/);
    expect(await violacoes(page)).toEqual([]);
    // Os atalhos do app esperam a resposta.
    await page.keyboard.press("Control+k");
    await page.keyboard.press("Control+Shift+O");
    await expect(dialogo(page).getByRole("button", { name: "Voltar" })).toBeFocused();
    expect(page.url()).toBe(endereco);
    expect(await abreSemSessao(browser, publico)).toBe(200);

    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(aviso(page)).toBeFocused();
    await expect(linkDe(page)).toHaveCount(0);
    await expect(titulo(page)).toHaveText("Conversa excluída");
    expect(await abreSemSessao(browser, publico)).toBe(404);
    expect(await violacoes(page)).toEqual([]);

    await page.keyboard.press("Tab");
    await expect(aviso(page).getByRole("button", { name: "Desfazer" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(linkDe(page)).toBeFocused();
    await expect(aviso(page)).toHaveCount(0);
    await expect(titulo(page)).toHaveText(NOME);
    await expect(page.getByRole("article", { name: "Resposta do assistente" })).toBeVisible();
    expect(await abreSemSessao(browser, publico)).toBe(200);
  });

  test("sem confirmação da API, cada tentativa é dita uma vez, com a pergunta ainda aberta", async ({
    page,
  }) => {
    await entrar(page);
    await page.route(`**/api/v1/conversas/${ID_DEMO}`, (rota) =>
      rota.request().method() === "DELETE" ? rota.fulfill({ status: 502, json: {} }) : rota.fallback(),
    );
    const ditaPor = await quemDiz(page, "Não foi possível confirmar a exclusão.");
    await pedirParaExcluir(page);
    await confirmar(page).click();
    await expect.poll(ditaPor).toEqual(["status"]);
    await expect(confirmar(page)).toHaveAccessibleDescription(/Não foi possível confirmar/);
    expect(await violacoes(page)).toEqual([]);
    await confirmar(page).click();
    await expect.poll(ditaPor).toEqual(["status", "status"]);
    await dialogo(page).getByRole("button", { name: "Voltar" }).click();
    await expect(dialogo(page)).toBeHidden();
    await expect(linkDe(page)).toBeVisible();
  });

  test("a janela alarga com o pedido em curso: a confirmação continua aberta e segue na barra", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 800, height: 800 });
    await entrar(page);
    let responder: (status: number) => void = () => {};
    await page.route(`**/api/v1/conversas/${ID_DEMO}`, async (rota) => {
      if (rota.request().method() !== "DELETE") return rota.fallback();
      const status = await new Promise<number>((resolver) => (responder = resolver));
      return status === 200 ? rota.fallback() : rota.fulfill({ status, json: {} });
    });
    const falhaDitaPor = await quemDiz(page, "Não foi possível confirmar a exclusão.");
    const exclusaoDitaPor = await quemDiz(page, "Conversa excluída. Dá para desfazer");
    const menu = page.getByRole("dialog", { name: "Menu" });
    await page.getByRole("button", { name: "Abrir menu" }).click();
    // O segundo clique cai no diálogo que está saindo, e não fecha o menu.
    await pedirParaExcluir(page);
    await dialogo(page).getByRole("button", { name: "Voltar" }).dblclick();
    await expect(dialogo(page)).toBeHidden();
    await expect(menu).toBeVisible();

    await pedirParaExcluir(page);
    await confirmar(page).click();
    const excluindo = dialogo(page).getByRole("button", { name: "Excluindo…" });
    await expect(excluindo).toBeVisible();
    await page.setViewportSize({ width: 1330, height: 800 });
    await expect(menu).toHaveCount(0);
    await expect(excluindo).toBeVisible();
    responder(502);
    await expect(confirmar(page)).toHaveAccessibleDescription(/Não foi possível confirmar/);
    expect(await falhaDitaPor()).toEqual(["status"]);

    await confirmar(page).click();
    await expect(excluindo).toBeVisible();
    responder(200);
    await expect(dialogo(page)).toBeHidden();
    await expect(lista(page)).toBeFocused();
    await expect(aviso(page).getByRole("button", { name: "Desfazer" })).toBeInViewport({ ratio: 1 });
    expect(await exclusaoDitaPor()).toEqual(["status"]);
    expect(await falhaDitaPor()).toEqual(["status"]);
  });

  test("o aviso sai sozinho em 5 s, e a conversa não volta nem ao recarregar", async ({ page }) => {
    await entrar(page);
    const naPagina = tempoDoAviso(page);
    await excluir(page);
    await page.mouse.move(900, 500);
    expect(await naPagina).toBeGreaterThan(4_900);
    await page.reload();
    await expect(linkDe(page, "Cálculo do imposto devido")).toBeVisible();
    await expect(linkDe(page)).toHaveCount(0);
    expect((await page.request.get(`/api/v1/conversas/${ID_DEMO}`)).status()).toBe(404);
  });

  test("a página e a lista lidas antes, que chegam depois, não a trazem de volta", async ({ page }) => {
    await entrar(page);
    // A API já respondeu aos dois pedidos. Só a entrega ao navegador atrasa.
    const pagina = await segurarRespostas(page, (url) => url.pathname === `/conversas/${ID_DEMO}`);
    await linkDe(page).click();
    await pagina.lida;
    const releitura = await segurarRespostas(page, (url) => url.pathname === "/api/v1/conversas");
    // Um nome novo em outra conversa pede a releitura da lista.
    await linkDe(page, "Cálculo do imposto devido").hover();
    await page.getByRole("button", { name: "Opções de Cálculo do imposto devido" }).click();
    await page.getByRole("menuitem", { name: "Renomear" }).click();
    await expect(page.getByRole("textbox", { name: "Nome da conversa" })).toBeFocused();
    await page.keyboard.type("Imposto de 2026");
    await page.keyboard.press("Enter");
    await expect(linkDe(page, "Imposto de 2026")).toBeVisible();
    await releitura.lida;

    await excluir(page);
    const entregue = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/conversas");
    pagina.soltar();
    releitura.soltar();
    expect(await (await entregue).text()).toContain(ID_DEMO);
    await expect(titulo(page)).toHaveText("Conversa excluída");
    await expect(linkDe(page, "Imposto de 2026")).toBeVisible();
    await expect(linkDe(page)).toHaveCount(0);

    await page.getByRole("button", { name: "Desfazer" }).click();
    await expect(titulo(page)).toHaveText(NOME);
    await expect(linkDe(page)).toBeVisible();
  });
});

test.describe("no celular", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("a confirmação abre sobre o menu, e o menu reaberto ainda oferece o desfazer", async ({ page }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    const abrirMenu = page.getByRole("button", { name: "Abrir menu" });
    await abrirMenu.tap();
    const gaveta = page.getByRole("dialog", { name: "Menu" });
    const pedir = async () => {
      await gaveta.getByRole("button", { name: `Opções de ${NOME}` }).tap();
      await page.getByRole("menuitem", { name: "Excluir" }).tap();
    };
    await pedir();
    await expect(confirmar(page)).toBeInViewport({ ratio: 1 });
    for (const botao of await dialogo(page).getByRole("button").all())
      expect((await botao.boundingBox())!.height).toBeGreaterThanOrEqual(40);
    expect(await violacoes(page)).toEqual([]);

    // Esc e o toque fora não excluem nada nem levam o menu junto.
    await page.keyboard.press("Escape");
    await expect(dialogo(page)).toBeHidden();
    await expect(gaveta.getByRole("button", { name: `Opções de ${NOME}` })).toBeFocused();
    await pedir();
    await page.touchscreen.tap(195, 780);
    await expect(confirmar(page)).toBeVisible();
    // Nem o segundo toque em "Voltar", com o diálogo já saindo.
    const voltar = (await dialogo(page).getByRole("button", { name: "Voltar" }).boundingBox())!;
    for (let toque = 0; toque < 2; toque += 1)
      await page.touchscreen.tap(voltar.x + voltar.width / 2, voltar.y + voltar.height / 2);
    await expect(dialogo(page)).toBeHidden();
    await expect(gaveta).toBeVisible();
    await pedir();

    await confirmar(page).tap();
    const desfazer = gaveta.getByRole("button", { name: "Desfazer" });
    await expect(desfazer).toBeInViewport({ ratio: 1 });
    expect((await desfazer.boundingBox())!.height).toBeGreaterThanOrEqual(40);
    expect(await violacoes(page)).toEqual([]);
    await gaveta.getByRole("button", { name: "Fechar menu" }).tap();
    await expect(gaveta).toBeHidden();
    await expect(titulo(page)).toHaveText("Conversa excluída");

    await abrirMenu.tap();
    await desfazer.tap();
    await expect(gaveta.getByRole("link", { name: NOME })).toBeVisible();
    await gaveta.getByRole("button", { name: "Fechar menu" }).tap();
    await expect(titulo(page)).toHaveText(NOME);
  });
});
