import { expect, test, type Locator, type Page } from "@playwright/test";
import { ID_DEMO } from "../mocks/dados.ts";
import { NOME_MOCK } from "../mocks/handlers.ts";
import type { ConversaExcluida, PaginaConversas } from "../src/lib/api/tipos.ts";
import { TOQUE_DUPLO_MS } from "../src/lib/toque-duplo.ts";
import {
  abreSemSessao,
  abrirConversa,
  abrirMenuSobre,
  caixaDe,
  criarLink,
  emCameraLenta,
  entrar,
  meioDe,
  porOndePassa,
  quemDiz,
  segurarRespostas,
  semPrazoNosAvisos,
  usarPonteiro,
  violacoes,
  type Ponteiro,
} from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const OUTRA = "Cálculo do imposto devido";
const TERCEIRA = "Pendências do dossiê CT-001";
const QUARTA = "Documentos exigidos para imóvel";
const QUINTA = "Ranking de complexidade dos dossiês";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas" });
const linkDe = (page: Page, nome = NOME) => lista(page).getByRole("link", { name: nome });
const dialogo = (page: Page) => page.getByRole("alertdialog", { name: "Excluir a conversa?" });
const aviso = (page: Page, nome = NOME) => page.getByRole("group", { name: `Conversa excluída. ${nome}` });
const desfazerDa = (page: Page, nome: string) => aviso(page, nome).getByRole("button", { name: "Desfazer" });
const titulo = (page: Page) => page.getByRole("heading", { level: 1 });

const confirmar = (page: Page) => dialogo(page).getByRole("button", { name: "Excluir conversa" });
const voltar = (page: Page) => dialogo(page).getByRole("button", { name: "Voltar" });
const DA_CONVERSA = `**/api/v1/conversas/${ID_DEMO}`;

/** O link está inteiro à vista com a lista parada. No caminho, ele pode passar por ali e ir embora. */
async function acabaAVista(page: Page, link: Locator) {
  const emMovimento = () =>
    lista(page).evaluate((no) =>
      [...no.querySelectorAll<HTMLElement>("section, li")]
        .map(({ style }) => `${style.height} ${style.transform}`)
        .filter((estilo) => /\d/.test(estilo)),
    );
  await expect.poll(emMovimento).toEqual([]);
  await expect(link).toBeInViewport({ ratio: 1 });
}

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
/** Exclui sem o ponteiro, que continua onde estava. */
async function excluirPeloTeclado(page: Page, nome: string) {
  await linkDe(page, nome).focus();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
  await page.keyboard.press("End");
  await expect(page.getByRole("menuitem", { name: "Excluir" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(voltar(page)).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(aviso(page, nome)).toBeFocused();
}
/**
 * A API responde assim ao desfazer desta conversa, mas só quando o teste chamar a função devolvida. Depois
 * de excluir: o endereço da exclusão é o mesmo da leitura.
 */
async function segurarODesfazer(page: Page, status: number, daConversa = DA_CONVERSA) {
  const solto = Promise.withResolvers<void>();
  await page.route(`${daConversa}/restaurar`, async (rota) => {
    const resposta = status === 200 ? { response: await rota.fetch() } : { status, json: {} };
    await solto.promise;
    await rota.fulfill(resposta);
  });
  if (status !== 200) await page.route(daConversa, (rota) => rota.fulfill({ status, json: {} }));
  return solto.resolve;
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
    await expect(voltar(page)).toBeFocused();
    await expect(dialogo(page)).toHaveAccessibleDescription(/e o link público dela deixa de abrir/);
    expect(await violacoes(page)).toEqual([]);
    // Os atalhos do app esperam a resposta.
    await page.keyboard.press("Control+k");
    await page.keyboard.press("Control+Shift+O");
    await expect(voltar(page)).toBeFocused();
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

  test("enquanto a confirmação sai da tela, uma tecla a mais não exclui nem repete", async ({ page }) => {
    await entrar(page);
    const exclusoes: string[] = [];
    page.on("request", (pedido) => void (pedido.method() === "DELETE" && exclusoes.push(pedido.url())));
    const saindo = dialogo(page).and(page.locator('[data-state="closed"]'));
    /** Com o foco em "Excluir conversa", responde e aperta Enter antes de o diálogo terminar de sair. */
    const responderEApertarEnter = async (resposta: "Escape" | "Enter") => {
      await pedirParaExcluir(page);
      await expect(voltar(page)).toBeFocused();
      await page.keyboard.press("Tab");
      await expect(confirmar(page)).toBeFocused();
      const noRitmoNormal = await emCameraLenta(page);
      await page.keyboard.press(resposta);
      await expect(saindo).toBeVisible();
      await page.keyboard.press("Enter");
      await expect(saindo).toBeVisible();
      await noRitmoNormal();
      await expect(dialogo(page)).toBeHidden();
    };
    await responderEApertarEnter("Escape");
    await expect(lista(page).getByRole("button", { name: `Opções de ${NOME}` })).toBeFocused();
    expect(exclusoes).toEqual([]);
    await responderEApertarEnter("Enter");
    await expect(aviso(page)).toBeFocused();
    expect(exclusoes).toHaveLength(1);
  });

  test("sem confirmação da API, cada tentativa é dita uma vez, com a pergunta ainda aberta", async ({
    page,
  }) => {
    await entrar(page);
    await page.route(DA_CONVERSA, (rota) =>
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
    await voltar(page).click();
    await expect(dialogo(page)).toBeHidden();
    await expect(linkDe(page)).toBeVisible();
  });

  test("a janela alarga com o pedido em curso: a confirmação continua aberta e segue na barra", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 800, height: 800 });
    await entrar(page);
    let responder: (status: number) => void = () => {};
    await page.route(DA_CONVERSA, async (rota) => {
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
    await voltar(page).dblclick();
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

  test("a primeira volta com a pessoa no aviso da segunda: o foco e o desfazer continuam nela", async ({
    page,
  }) => {
    await entrar(page);
    await excluir(page);
    const daPrimeira = await segurarRespostas(page, (url) => url.pathname.endsWith(`${ID_DEMO}/restaurar`));
    const desfazer = page.getByRole("button", { name: "Desfazer" });
    await desfazer.click();
    await daPrimeira.lida;
    await pedirParaExcluir(page, OUTRA);
    await expect(voltar(page)).toBeFocused();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(aviso(page, OUTRA)).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(desfazer).toBeFocused();
    daPrimeira.soltar();
    await expect(linkDe(page)).toBeVisible();
    await expect(desfazer).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(linkDe(page, OUTRA)).toBeFocused();
  });

  test("o aviso que entra debaixo do ponteiro parado espera por ele, e o de antes não sai do lugar", async ({
    page,
  }) => {
    await entrar(page);
    await excluir(page);
    const daPrimeira = aviso(page);
    await daPrimeira.hover();
    const antes = (await daPrimeira.boundingBox())!;
    // O fim do nome é o que distingue duas parecidas: uma linha só o cortaria.
    const inteiro = (p: Element) => p.scrollWidth <= p.clientWidth && p.scrollHeight <= p.clientHeight;
    expect(await daPrimeira.getByText(NOME).evaluate(inteiro)).toBe(true);
    // O segundo entra logo acima, onde o ponteiro já está quando a confirmação sai da página.
    await page.mouse.move(antes.x + 20, antes.y - 20);
    await excluirPeloTeclado(page, OUTRA);
    expect(await daPrimeira.boundingBox()).toEqual(antes);
    await titulo(page).evaluate((elemento) => {
      elemento.tabIndex = -1;
      elemento.focus();
    });
    await page.waitForTimeout(6_000);
    await expect(aviso(page, OUTRA)).toBeVisible();
    await expect(daPrimeira).toBeVisible();
    await page.mouse.move(antes.x + 600, antes.y - 300);
    await expect(aviso(page, OUTRA)).toHaveCount(0, { timeout: 7_000 });
    await expect(daPrimeira).toHaveCount(0);
  });

  test("a pilha de avisos não rola enquanto um deles entra", async ({ page }) => {
    await entrar(page);
    const vistas = await lista(page).evaluateHandle((no) => {
      const pilha = no.nextElementSibling!;
      const sobras = new Set<number>();
      const olhar = () => {
        sobras.add(pilha.scrollHeight - pilha.clientHeight);
        requestAnimationFrame(olhar);
      };
      olhar();
      return sobras;
    });
    await excluir(page);
    await expect(aviso(page)).toBeVisible();
    expect(await vistas.evaluate((sobras) => [...sobras])).toEqual([0]);
  });

  test.describe("com o ponteiro parado em um aviso, nenhum sai do lugar, e o clique é do que estava ali", () => {
    test.use({ viewport: { width: 1366, height: 800 } });
    // O nome da primeira cabe em uma linha ao lado de "Desfazer", e em duas ao lado de "Tentar de novo".
    const PRIMEIRA = OUTRA;
    const SEGUNDA = NOME;
    /** Exclui a primeira, pede para desfazer e exclui as outras, com o ponteiro parado no Desfazer da segunda. */
    async function pararNaSegunda(page: Page, status: number, outras: string[]) {
      await entrar(page);
      const caminhoDa = async (nome: string) => `/api/v1${await linkDe(page, nome).getAttribute("href")}`;
      const [daPrimeira, daSegunda] = [await caminhoDa(PRIMEIRA), await caminhoDa(SEGUNDA)];
      await excluir(page, PRIMEIRA);
      const soltar = await segurarODesfazer(page, status, `**${daPrimeira}`);
      // O ponteiro nos avisos segura todos eles.
      await desfazerDa(page, PRIMEIRA).click();
      for (const nome of outras) await excluirPeloTeclado(page, nome);
      const desfazer = desfazerDa(page, SEGUNDA);
      await desfazer.hover();
      const { x, y, width, height } = (await desfazer.boundingBox())!;
      await page.mouse.move(x + width / 2, y + height / 2 + 8);
      const lugares = await porOndePassa(desfazer);
      /** Clica sem mover o ponteiro. O clique de um localizador o levaria até o botão, onde ele estivesse. */
      const clicarOndeEstou = async () => {
        expect(await lugares()).toHaveLength(1);
        const pedido = page.waitForRequest((pedido) => pedido.method() === "POST");
        await page.mouse.down();
        await page.mouse.up();
        expect(new URL((await pedido).url()).pathname).toBe(`${daSegunda}/restaurar`);
        await expect(linkDe(page, SEGUNDA)).toBeFocused();
      };
      return { soltar, clicarOndeEstou };
    }

    for (const [desfecho, status, acao] of [
      ["volta", 200, null],
      ["não volta mais", 404, "Fechar"],
      ["pode ter voltado", 503, "Tentar de novo"],
    ] as const) {
      test(`a de baixo ${desfecho}, e outra ainda entra`, async ({ page }) => {
        await semPrazoNosAvisos(page);
        const { soltar, clicarOndeEstou } = await pararNaSegunda(page, status, [SEGUNDA, TERCEIRA]);
        soltar();
        await expect(acao ? page.getByRole("button", { name: acao }) : linkDe(page, PRIMEIRA)).toBeVisible();
        await excluirPeloTeclado(page, QUARTA);
        await page.waitForTimeout(500);
        await clicarOndeEstou();
        await expect(linkDe(page, TERCEIRA)).toHaveCount(0);
        await expect(desfazerDa(page, TERCEIRA)).toBeInViewport({ ratio: 1 });
      });
    }

    test("a de baixo volta, e a de cima, já sozinha, não vence", async ({ page }) => {
      const { soltar, clicarOndeEstou } = await pararNaSegunda(page, 200, [SEGUNDA]);
      soltar();
      await expect(linkDe(page, PRIMEIRA)).toBeVisible();
      await page.waitForTimeout(6_000);
      await clicarOndeEstou();
    });

    test("o clique a mais em Desfazer não cai na conversa que estava atrás do aviso", async ({ page }) => {
      await entrar(page);
      const altura = () => lista(page).evaluate((no) => no.clientHeight);
      const inteira = await altura();
      await excluir(page);
      const doAviso = await aviso(page).elementHandle();
      const ponto = await meioDe(desfazerDa(page, NOME));
      const mouse = await usarPonteiro(page, "mouse");
      const agora = Date.now();
      await mouse.clicar(ponto, agora);
      await expect(linkDe(page)).toBeFocused();
      await expect.poll(() => doAviso!.evaluate((no) => getComputedStyle(no).opacity)).toBe("0");
      const cliques = await page.evaluateHandle(() => {
        const alvos: boolean[] = [];
        addEventListener("click", ({ target }) => alvos.push((target as Element).closest("nav") !== null));
        return alvos;
      });
      // O segundo de um duplo é do aviso. O que vem depois encontra o lugar dele vazio.
      await mouse.clicar(ponto, agora + 2 * TOQUE_DUPLO_MS);
      expect(await cliques.jsonValue()).toEqual([false]);
      expect(await altura()).toBeLessThan(inteira);
      // Quando o ponteiro sai dali, a lista ocupa o espaço.
      await page.mouse.move(900, 400);
      await expect.poll(altura).toBe(inteira);
    });
  });

  test.describe("a pilha rola atrás do foco, e outro aviso fica debaixo do mouse parado", () => {
    const sobOMouse = (botao: Locator) => botao.evaluate((no) => no.matches(":hover"));
    const caminhoDoDesfazer = async (page: Page, nome: string) =>
      `/api/v1${await linkDe(page, nome).getAttribute("href")}/restaurar`;
    async function centroDe(botao: Locator) {
      const { x, y, width, height } = (await botao.boundingBox())!;
      return [x + width / 2, y + height / 2] as const;
    }
    /** O clique sem mover o ponteiro. O de um localizador o levaria até o botão, onde ele estivesse. */
    async function clicarSemMover(page: Page) {
      await page.mouse.down();
      await page.mouse.up();
    }
    /** Entra e exclui as conversas: a primeira pelo mouse, e as outras pelo teclado. */
    async function excluirVarias(page: Page, altura: number, nomes: readonly string[]) {
      await semPrazoNosAvisos(page);
      await page.setViewportSize({ width: 1366, height: altura });
      await entrar(page);
      await excluir(page, nomes[0]);
      for (const nome of nomes.slice(1)) await excluirPeloTeclado(page, nome);
    }
    /** O clique parado não faz nada: uma volta pedida apareceria, porque o teste segura a resposta dela. */
    async function cliqueParadoNaoFazNada(page: Page) {
      const presa = await segurarRespostas(page, (url) => url.pathname.endsWith("/restaurar"));
      const avisos = await page.getByRole("button", { name: "Desfazer" }).count();
      await clicarSemMover(page);
      await expect(page.getByRole("button", { name: "Desfazer" })).toHaveCount(avisos);
      await expect(page.getByRole("button", { name: "Desfazendo…" })).toHaveCount(0);
      presa.soltar();
    }

    /** Exclui a última com o mouse parado no Desfazer da penúltima: a que entra fica debaixo dele. */
    async function trocarDebaixoDoMouse(page: Page, altura: number, nomes: readonly string[]) {
      const [penultima, ultima] = nomes.slice(-2) as [string, string];
      await excluirVarias(page, altura, nomes.slice(0, -1));
      const ponto = await centroDe(desfazerDa(page, penultima));
      await page.mouse.move(...ponto);
      const daUltima = await caminhoDoDesfazer(page, ultima);
      await excluirPeloTeclado(page, ultima);
      await expect.poll(() => sobOMouse(desfazerDa(page, ultima))).toBe(true);
      await cliqueParadoNaoFazNada(page);
      /** A pessoa escolhe ali de outro jeito, e o pedido é da que ela vê. */
      return async (escolher: (x: number, y: number) => Promise<void>) => {
        const pedido = page.waitForRequest((pedido) => pedido.method() === "POST");
        await escolher(...ponto);
        expect(new URL((await pedido).url()).pathname).toBe(daUltima);
        await expect(linkDe(page, ultima)).toBeFocused();
      };
    }
    const TRES = [NOME, OUTRA, TERCEIRA];

    for (const [altura, nomes] of [
      [768, [...TRES, QUARTA, QUINTA]],
      [420, TRES],
    ] as const) {
      test(`${nomes.length} avisos a ${altura} px de altura: o clique não desfaz nada até o mouse se mover`, async ({
        page,
      }) => {
        const desfazer = await trocarDebaixoDoMouse(page, altura, nomes);
        await desfazer(async (x, y) => {
          await page.mouse.move(x + 1, y);
          await clicarSemMover(page);
        });
      });
    }

    test("o teclado vale com o mouse parado", async ({ page }) => {
      const desfazer = await trocarDebaixoDoMouse(page, 420, TRES);
      await desfazer(async () => {
        await aviso(page, TERCEIRA).focus();
        await page.keyboard.press("Tab");
        await page.keyboard.press("Enter");
      });
    });

    test.describe("na tela que também é de toque", () => {
      test.use({ hasTouch: true });
      test("o toque vale com o mouse parado", async ({ page }) => {
        const desfazer = await trocarDebaixoDoMouse(page, 420, TRES);
        await desfazer((x, y) => page.touchscreen.tap(x, y));
      });
    });

    test("nem o mouse que chegou com a confirmação ainda por cima", async ({ page }) => {
      await excluirVarias(page, 420, [NOME, OUTRA]);
      const ponto = await centroDe(desfazerDa(page, OUTRA));
      const daTerceira = (await linkDe(page, TERCEIRA).getAttribute("href"))!;
      const presa = await segurarRespostas(page, (url) => url.pathname.endsWith(daTerceira));
      const excluindo = excluirPeloTeclado(page, TERCEIRA);
      await presa.lida;
      await page.mouse.move(...ponto);
      presa.soltar();
      await excluindo;
      await expect.poll(() => sobOMouse(desfazerDa(page, TERCEIRA))).toBe(true);
      await cliqueParadoNaoFazNada(page);
    });

    test("nem o mouse que já estava parado ali quando o menu abriu", async ({ page }) => {
      await excluirVarias(page, 420, [NOME, OUTRA]);
      await page.setViewportSize({ width: 900, height: 420 });
      const abrirMenu = page.getByRole("button", { name: "Abrir menu" });
      await abrirMenu.press("Enter");
      // O menu entra deslizando da esquerda.
      const menu = page.getByRole("dialog", { name: "Menu" });
      await expect.poll(async () => (await menu.boundingBox())!.x).toBe(0);
      const ponto = await centroDe(desfazerDa(page, OUTRA));
      await page.getByRole("button", { name: "Fechar menu" }).press("Enter");
      await expect(lista(page)).toBeHidden();
      await page.mouse.move(...ponto);
      await abrirMenu.press("Enter");
      await excluirPeloTeclado(page, TERCEIRA);
      await expect.poll(() => sobOMouse(desfazerDa(page, TERCEIRA))).toBe(true);
      await cliqueParadoNaoFazNada(page);
    });

    test("com o mouse parado no lugar de quem voltou, a pilha só rola até o outro quando ele sai", async ({
      page,
    }) => {
      await excluirVarias(page, 420, [NOME, OUTRA]);
      await page.mouse.move(...(await centroDe(desfazerDa(page, OUTRA))));
      const lugares = await porOndePassa(desfazerDa(page, NOME));
      await clicarSemMover(page);
      await expect(linkDe(page, OUTRA)).toBeFocused();
      await page.waitForTimeout(1_000);
      expect(await lugares()).toHaveLength(1);
      await expect(desfazerDa(page, NOME)).not.toBeInViewport({ ratio: 1 });
      await page.mouse.move(900, 200);
      await expect(desfazerDa(page, NOME)).toBeInViewport({ ratio: 1 });
    });

    test("com um aviso inteiro à vista, a pilha fica como a pessoa a deixou", async ({ page }) => {
      await excluirVarias(page, 420, TRES);
      await page.mouse.move(...(await centroDe(desfazerDa(page, TERCEIRA))));
      await page.mouse.wheel(0, 60);
      const rolagem = () => aviso(page, OUTRA).evaluate((no) => no.parentElement!.parentElement!.scrollTop);
      await expect.poll(rolagem).toBe(60);
      await expect(desfazerDa(page, OUTRA)).toBeInViewport({ ratio: 1 });
      await linkDe(page, QUARTA).focus();
      await page.mouse.move(900, 200);
      await page.waitForTimeout(1_000);
      expect(await rolagem()).toBe(60);
    });

    test("mas vale o clique no aviso que a roda trouxe", async ({ page }) => {
      await excluirVarias(page, 420, TRES);
      await page.mouse.move(...(await centroDe(desfazerDa(page, TERCEIRA))));
      await page.mouse.wheel(0, 72);
      await expect.poll(() => sobOMouse(desfazerDa(page, OUTRA))).toBe(true);
      await clicarSemMover(page);
      await expect(linkDe(page, OUTRA)).toBeFocused();
    });
  });

  test.describe("a janela muda de largura e fica sem lista: o foco vai para o botão que a abre", () => {
    const abrirMenu = (page: Page) => page.getByRole("button", { name: "Abrir menu" });
    async function estreitar(page: Page) {
      await page.setViewportSize({ width: 390, height: 800 });
      await expect(lista(page)).toBeHidden();
    }

    for (const [resposta, teclas, ditas] of [
      ["desistir", ["Enter"], []],
      ["excluir", ["Tab", "Enter"], ["status"]],
    ] as const) {
      test(`estreita com a pergunta aberta, ao ${resposta}`, async ({ page }) => {
        await entrar(page);
        const ditaPor = await quemDiz(page, "Conversa excluída. Dá para desfazer");
        await pedirParaExcluir(page);
        await expect(voltar(page)).toBeFocused();
        await estreitar(page);
        for (const tecla of teclas) await page.keyboard.press(tecla);
        await expect(dialogo(page)).toBeHidden();
        await expect(abrirMenu(page)).toBeFocused();
        await expect.poll(ditaPor).toEqual(ditas);
      });
    }

    test("alarga com a pergunta aberta, e a barra está recolhida", async ({ page }) => {
      await entrar(page);
      await page.getByRole("button", { name: "Recolher barra lateral" }).click();
      await page.setViewportSize({ width: 800, height: 800 });
      await abrirMenu(page).click();
      await pedirParaExcluir(page);
      await expect(voltar(page)).toBeFocused();
      await page.setViewportSize({ width: 1330, height: 800 });
      await expect(page.getByRole("dialog", { name: "Menu" })).toHaveCount(0);
      await page.keyboard.press("Enter");
      await expect(dialogo(page)).toBeHidden();
      await expect(page.getByRole("button", { name: "Abrir barra lateral" })).toBeFocused();
    });

    test("estreita com a pessoa no aviso, e o menu ainda oferece o desfazer", async ({ page }) => {
      await entrar(page);
      await pedirParaExcluir(page);
      await expect(voltar(page)).toBeFocused();
      await page.keyboard.press("Tab");
      await page.keyboard.press("Enter");
      await expect(aviso(page)).toBeFocused();
      await estreitar(page);
      await expect(abrirMenu(page)).toBeFocused();
      await page.keyboard.press("Enter");
      await page.getByRole("button", { name: "Desfazer" }).click();
      await expect(linkDe(page)).toBeFocused();
    });
  });

  test.describe("a API não responde ao desfazer", () => {
    /** Com a conversa aberta, exclui e desfaz. `valeu`: a API a devolveu, e só a resposta se perdeu. */
    async function desfazerSemResposta(page: Page, { valeu }: { valeu: boolean }) {
      await entrar(page);
      await abrirConversa(page, ID_DEMO);
      await excluir(page);
      const caida = { status: 503, json: {} };
      await page.route(`${DA_CONVERSA}/restaurar`, async (rota) => {
        if (valeu) await rota.fetch();
        await rota.fulfill(caida);
      });
      let leituras = 0;
      await page.route(/\/api\/v1\/conversas(\?|\/\w+$)/, (rota) => {
        leituras += 1;
        return rota.fulfill(caida);
      });
      await page.getByRole("button", { name: "Desfazer" }).click();
      await expect(page.getByRole("button", { name: "Tentar de novo" })).toBeFocused();
      leituras = 0;
      await page.keyboard.press("Escape");
      await expect(page.locator("[data-aviso]")).toHaveCount(0);
      // A lista e a conversa são lidas de novo, e a conversa mais de uma vez.
      await expect.poll(() => leituras).toBeGreaterThan(2);
      await expect(titulo(page)).toHaveText("Conversa excluída");
      await expect(page.getByRole("textbox", { name: "Pergunta" })).toHaveCount(0);
      await expect(linkDe(page)).toHaveCount(0);
      await page.unrouteAll({ behavior: "wait" });
    }

    test("fechar o aviso não traz de volta o que se via antes de excluir", async ({ page }) => {
      await desfazerSemResposta(page, { valeu: false });
      expect((await page.waitForResponse(DA_CONVERSA, { timeout: 20_000 })).status()).toBe(404);
      await expect(titulo(page)).toHaveText("Conversa excluída");
      await expect(linkDe(page)).toHaveCount(0);
    });

    test("se ela tinha voltado, reaparece quando a API confirma", async ({ page }) => {
      await desfazerSemResposta(page, { valeu: true });
      await expect(linkDe(page)).toBeVisible({ timeout: 20_000 });
      await expect(titulo(page)).toHaveText(NOME);
      await expect(page.getByRole("article", { name: "Resposta do assistente" })).toBeVisible();
      await expect(page.getByRole("textbox", { name: "Pergunta" })).toBeEnabled();
    });
  });

  test("com o menu fechado, a resposta a caminho para quando o prazo da API passa", async ({ page }) => {
    await page.setViewportSize({ width: 800, height: 800 });
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    // Aqui a API desfaz por 3 s, e não por 30.
    await page.route(DA_CONVERSA, async (rota) => {
      if (rota.request().method() !== "DELETE") return rota.fallback();
      const resposta = await rota.fetch();
      const { excluida_em } = (await resposta.json()) as ConversaExcluida;
      const desfazer_ate = new Date(Date.parse(excluida_em) + 3_000).toISOString();
      await rota.fulfill({ response: resposta, json: { excluida_em, desfazer_ate } });
    });
    await page.route("**/api/v1/chat", () => {});
    const interrompida = page.waitForEvent("requestfailed", (pedido) => pedido.url().endsWith("/v1/chat"));
    const perguntada = page.waitForRequest("**/api/v1/chat");
    await page.getByRole("textbox", { name: "Pergunta" }).fill("E os imóveis?");
    await page.keyboard.press("Enter");
    await perguntada;
    await page.getByRole("button", { name: "Abrir menu" }).click();
    await excluir(page);
    await page.getByRole("button", { name: "Fechar menu" }).click();
    await expect(page.getByRole("dialog", { name: "Menu" })).toBeHidden();
    expect((await interrompida).failure()?.errorText).toBe("net::ERR_ABORTED");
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
    // Com o ponteiro nele, o aviso não some enquanto as respostas chegam.
    await aviso(page).hover();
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

  for (const [largura, nome] of [
    [320, "abc12345".repeat(8)],
    [390, "a".repeat(120)],
  ] as const) {
    test(`a ${largura} px, um nome sem espaços cabe na confirmação`, async ({ page }) => {
      await page.setViewportSize({ width: largura, height: 640 });
      await page.route("**/api/v1/conversas?*", async (rota) => {
        const resposta = await rota.fetch();
        const pagina = (await resposta.json()) as PaginaConversas;
        const itens = pagina.itens.map((c) => (c.id === ID_DEMO ? { ...c, titulo: nome } : c));
        await rota.fulfill({ response: resposta, json: { ...pagina, itens } });
      });
      await entrar(page);
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      await page.getByRole("button", { name: `Opções de ${nome}` }).tap();
      await page.getByRole("menuitem", { name: "Excluir" }).tap();
      await expect(dialogo(page)).toHaveAccessibleDescription(new RegExp(nome));
      for (const botao of [voltar(page), confirmar(page)]) await expect(botao).toBeInViewport({ ratio: 1 });
      const fundo = page.locator("[data-confirmacao]");
      expect(await fundo.evaluate((no) => no.scrollWidth - no.clientWidth)).toBe(0);
    });
  }

  async function excluirPeloToque(page: Page, nome: string) {
    await page.getByRole("button", { name: `Opções de ${nome}` }).tap();
    await page.getByRole("menuitem", { name: "Excluir" }).tap();
    await confirmar(page).tap();
    await expect(dialogo(page)).toBeHidden();
  }

  test("a 320 px, o aviso tem o mesmo lugar e o mesmo tamanho em todas as fases, sem cortar o que diz", async ({
    page,
  }) => {
    await semPrazoNosAvisos(page);
    await page.setViewportSize({ width: 320, height: 640 });
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await excluirPeloToque(page, NOME);
    const unico = page.getByRole("group");
    await unico.hover();
    const lugares = await porOndePassa(unico);
    const inteiro = (p: Element) => p.scrollWidth <= p.clientWidth && p.scrollHeight <= p.clientHeight;
    const conferir = async () => {
      for (const texto of await unico.locator("p").all()) expect(await texto.evaluate(inteiro)).toBe(true);
      expect(await lugares()).toHaveLength(1);
    };
    await conferir();
    const dedo = await usarPonteiro(page, "touch");
    let agora = Date.now();
    for (const [status, acao, depois] of [
      [503, "Desfazer", "Tentar de novo"],
      [404, "Tentar de novo", "Fechar"],
    ] as const) {
      const soltar = await segurarODesfazer(page, status);
      // Um toque de cada vez, e não um duplo.
      agora += 2 * TOQUE_DUPLO_MS;
      await dedo.clicar(await meioDe(unico.getByRole("button", { name: acao })), agora);
      await expect(unico.getByRole("button", { name: "Desfazendo…" })).toBeVisible();
      await conferir();
      soltar();
      await expect(unico.getByRole("button", { name: depois })).toBeVisible();
      await conferir();
    }
  });

  test.describe("a pilha de avisos rola quando não cabe em metade do espaço da lista", () => {
    const deitar = (page: Page) => page.setViewportSize({ width: 740, height: 320 });
    const gaveta = (page: Page) => page.getByRole("dialog", { name: "Menu" });
    /** Outro toque no lugar do anterior, e não o segundo de um duplo, por mais rápida que seja a máquina. */
    const tocarDeNovo = async (page: Page, botao: Locator) =>
      (await usarPonteiro(page, "touch")).clicar(await meioDe(botao), Date.now() + 2 * TOQUE_DUPLO_MS);
    /** Arrasta o dedo na vertical, a partir do meio dos avisos. */
    async function arrastar(page: Page, distancia: number) {
      const daLista = (await lista(page).boundingBox())!;
      const doSair = (await gaveta(page).getByRole("button", { name: "Sair" }).boundingBox())!;
      const cdp = await page.context().newCDPSession(page);
      const tocar = (type: "touchStart" | "touchMove", y: number) =>
        cdp.send("Input.dispatchTouchEvent", { type, touchPoints: [{ x: 100, y }] });
      const inicio = Math.round((daLista.y + daLista.height + doSair.y) / 2);
      await tocar("touchStart", inicio);
      for (let passo = 1; passo <= 10; passo += 1)
        await tocar("touchMove", inicio + (distancia * passo) / 10);
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    }

    test("o celular deita com quatro: as duas pontas ao alcance do teclado e do toque, e a lista também", async ({
      page,
    }) => {
      await semPrazoNosAvisos(page);
      await page.setViewportSize({ width: 390, height: 800 });
      await entrar(page);
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      const todas = [NOME, OUTRA, TERCEIRA, QUARTA];
      for (const nome of todas) await excluirPeloToque(page, nome);
      await deitar(page);

      const sair = gaveta(page).getByRole("button", { name: "Sair" });
      await expect(sair).toBeInViewport({ ratio: 1 });
      const ultima = lista(page)
        .getByRole("button", { name: /^Opções de / })
        .last();
      await ultima.focus();
      await expect(ultima).toBeInViewport({ ratio: 1 });
      for (const nome of todas.toReversed()) {
        await page.keyboard.press("Tab");
        await expect(desfazerDa(page, nome)).toBeFocused();
        await expect(desfazerDa(page, nome)).toBeInViewport({ ratio: 1 });
      }
      const arquivadas = gaveta(page).getByRole("button", { name: "Arquivadas" });
      await expect(arquivadas).toBeInViewport({ ratio: 1 });
      await page.keyboard.press("Tab");
      await expect(arquivadas).toBeFocused();
      await page.keyboard.press("Tab");
      await expect(gaveta(page).getByRole("button", { name: `Conta de ${NOME_MOCK}` })).toBeFocused();
      await page.keyboard.press("Tab");
      await expect(sair).toBeFocused();
      expect(await violacoes(page)).toEqual([]);

      await arrastar(page, 600);
      await expect(desfazerDa(page, QUARTA)).toBeInViewport({ ratio: 1 });
      await desfazerDa(page, QUARTA).tap();
      await expect(linkDe(page, QUARTA)).toBeFocused();
      await acabaAVista(page, linkDe(page, QUARTA));
      await arrastar(page, -600);
      await expect(desfazerDa(page, NOME)).toBeInViewport({ ratio: 1 });
      await tocarDeNovo(page, desfazerDa(page, NOME));
      // Esta volta com o grupo dela, que tinha ficado sem nenhuma.
      await expect(linkDe(page)).toBeFocused();
      await acabaAVista(page, linkDe(page));
    });

    for (const ponta of ["começo", "fim"] as const) {
      test(`com os quadros lentos e a lista no ${ponta}, a linha que volta cresce antes de o grupo parar, e termina inteira à vista`, async ({
        page,
      }) => {
        await semPrazoNosAvisos(page);
        await deitar(page);
        await entrar(page);
        await page.getByRole("button", { name: "Abrir menu" }).tap();
        for (const nome of [NOME, QUARTA]) await excluirPeloToque(page, nome);
        const rola = lista(page).locator("[data-rola]");
        await rola.evaluate((no, ponta) => {
          no.scrollTop = ponta === "fim" ? no.scrollHeight : 0;
          const gastar = () => {
            const ate = performance.now() + 160;
            while (performance.now() < ate);
            requestAnimationFrame(gastar);
          };
          gastar();
        }, ponta);
        await desfazerDa(page, QUARTA).tap();
        await expect(linkDe(page, QUARTA)).toBeFocused();
        await acabaAVista(page, linkDe(page, QUARTA));
      });
    }

    test("sobra à vista só o lugar de quem voltou: aparece o aviso mais perto, e não debaixo do segundo toque", async ({
      page,
    }) => {
      await semPrazoNosAvisos(page);
      await deitar(page);
      await entrar(page);
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      for (const nome of [NOME, OUTRA, TERCEIRA]) await excluirPeloToque(page, nome);
      await expect(desfazerDa(page, TERCEIRA)).toBeInViewport({ ratio: 1 });
      // Medida na página: a máquina lenta atrasa o teste, e não esta conta.
      const pausa = page.evaluate(
        () =>
          new Promise<number>((terminar) => {
            const pilha = document.querySelector("[data-aviso]")!.parentElement!.parentElement!;
            let saiu = 0;
            new MutationObserver(() => (saiu ||= performance.now())).observe(pilha, {
              attributeFilter: ["data-aviso"],
              subtree: true,
            });
            pilha.addEventListener("scroll", () => terminar(performance.now() - saiu), { once: true });
          }),
      );
      await desfazerDa(page, TERCEIRA).tap();
      await expect(linkDe(page, TERCEIRA)).toBeFocused();
      expect(await pausa).toBeGreaterThan(400);
      await expect(desfazerDa(page, OUTRA)).toBeInViewport({ ratio: 1 });

      // O mesmo quando o que sobra está acima.
      await arrastar(page, -600);
      await expect(desfazerDa(page, NOME)).toBeInViewport({ ratio: 1 });
      await tocarDeNovo(page, desfazerDa(page, NOME));
      await expect(linkDe(page)).toBeFocused();
      await expect(desfazerDa(page, OUTRA)).toBeInViewport({ ratio: 1 });
    });

    test("o celular deita com o lugar de cima vazio: aparece o aviso que há", async ({ page }) => {
      await semPrazoNosAvisos(page);
      await page.setViewportSize({ width: 390, height: 800 });
      await entrar(page);
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      for (const nome of [NOME, OUTRA]) await excluirPeloToque(page, nome);
      await desfazerDa(page, OUTRA).tap();
      await expect(linkDe(page, OUTRA)).toBeFocused();
      await page.waitForTimeout(1_000);
      await deitar(page);
      await expect(desfazerDa(page, NOME)).toBeInViewport({ ratio: 1 });
    });

    test("com o celular deitado, o aviso da que acabou de sair é o que aparece", async ({ page }) => {
      await semPrazoNosAvisos(page);
      await deitar(page);
      await entrar(page);
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      for (const nome of [NOME, OUTRA, TERCEIRA]) {
        await excluirPeloToque(page, nome);
        await expect(desfazerDa(page, nome)).toBeInViewport({ ratio: 1 });
        // O próximo entra em cima, e a pessoa está vendo o de baixo.
        await arrastar(page, -600);
        await expect(desfazerDa(page, NOME)).toBeInViewport({ ratio: 1 });
      }
      // Quem fecha o menu e o reabre vê o mais novo.
      await gaveta(page).getByRole("button", { name: "Fechar menu" }).tap();
      await expect(gaveta(page)).toBeHidden();
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      await expect(desfazerDa(page, TERCEIRA)).toBeInViewport({ ratio: 1 });
    });
  });

  test.describe("a confirmação abre debaixo do ponteiro, e só responde ao gesto que começa nela", () => {
    const DE_BAIXO = "Itens sem documento em CT-004";
    const opcoes = (page: Page) => page.getByRole("button", { name: `Opções de ${DE_BAIXO}` });
    const excluirNoMenu = (page: Page) => page.getByRole("menuitem", { name: "Excluir" });

    /** O menu aberto, com "Excluir" em cima de onde vai ficar o botão que confirma. */
    async function abrirNoLugar(page: Page, tipo: Ponteiro) {
      let exclusoes = 0;
      page.on("request", (pedido) => {
        if (pedido.method() === "DELETE") exclusoes++;
      });
      await entrar(page);
      await page.getByRole("button", { name: "Abrir menu" }).tap();
      await opcoes(page).tap();
      await excluirNoMenu(page).tap();
      const alvo = await caixaDe(confirmar(page));
      await page.keyboard.press("Escape");
      await expect(dialogo(page)).toBeHidden();
      const ponto = await abrirMenuSobre(page, DE_BAIXO, "Excluir", alvo);
      const ponteiro = await usarPonteiro(page, tipo);
      return {
        ponto,
        ponteiro,
        exclusoes: () => exclusoes,
        /** Nada mudou na pergunta, e um gesto inteiro ainda a responde, uma vez. */
        async conferir(comOFoco = voltar(page)) {
          await expect(confirmar(page)).toHaveText("Excluir conversa");
          await expect(comOFoco).toBeFocused();
          expect(exclusoes).toBe(0);
          await ponteiro.clicar(ponto, Date.now() + 2 * TOQUE_DUPLO_MS);
          await expect(aviso(page, DE_BAIXO)).toBeVisible();
          expect(exclusoes).toBe(1);
        },
      };
    }

    for (const [nome, tipo] of [
      ["o dedo", "touch"],
      ["o mouse", "mouse"],
      ["a caneta", "pen"],
    ] as const) {
      test(`${nome} já estava no item quando o Enter a abriu`, async ({ page }) => {
        const { ponto, ponteiro, conferir } = await abrirNoLugar(page, tipo);
        await page.keyboard.press("End");
        await ponteiro.pressionar(ponto, Date.now());
        await page.keyboard.press("Enter");
        await expect(voltar(page)).toBeFocused();
        // Só o do toque é de quem está debaixo na saída. Nos outros não há clique: quem recebeu o começo sumiu.
        await ponteiro.soltar(ponto, Date.now(), tipo === "touch" ? "click" : "pointerup");
        await conferir();
      });

      test(`${nome} pressiona pela segunda vez de um duplo, e só solta depois do prazo`, async ({ page }) => {
        const { ponto, ponteiro, conferir } = await abrirNoLugar(page, tipo);
        const primeiro = Date.now();
        await ponteiro.clicar(ponto, primeiro);
        await expect(voltar(page)).toBeFocused();
        await ponteiro.pressionar(ponto, primeiro + 330);
        await page.waitForTimeout(TOQUE_DUPLO_MS);
        await ponteiro.soltar(ponto, Date.now() + TOQUE_DUPLO_MS);
        await conferir();
      });
    }

    /** O dedo aperta o item, o Enter abre a pergunta, e o dedo continua na tela. */
    async function abrirComODedoNaTela(page: Page) {
      const lugar = await abrirNoLugar(page, "touch");
      await page.keyboard.press("End");
      await lugar.ponteiro.pressionar(lugar.ponto, Date.now());
      await page.keyboard.press("Enter");
      await expect(voltar(page)).toBeFocused();
      return lugar;
    }

    for (const [nome, tipo] of [
      ["o mouse", "mouse"],
      ["a caneta", "pen"],
    ] as const)
      test(`${nome} aperta o botão e sai dele: o dedo que já estava no item não aproveita`, async ({
        page,
      }) => {
        const { ponto, ponteiro: dedo, exclusoes, conferir } = await abrirComODedoNaTela(page);
        const outro = await usarPonteiro(page, tipo);
        const fora = { x: 8, y: 8 };
        await outro.arrastar(ponto, fora, Date.now());
        await dedo.soltar(ponto, Date.now());
        await expect(confirmar(page)).toHaveText("Excluir conversa");
        expect(exclusoes()).toBe(0);
        // Depois do clique do dedo, o navegador não entrega outro a quem ainda estava apertado.
        await outro.soltar(fora, Date.now(), "pointerup");
        // Quem apertou o botão levou o foco até ele.
        await conferir(confirmar(page));
      });

    test("o clique direito no botão não vale, e o dedo que já estava no item não o aproveita", async ({
      page,
    }) => {
      const { ponto, ponteiro: dedo, exclusoes, conferir } = await abrirComODedoNaTela(page);
      const direito = await usarPonteiro(page, "mouse", "right");
      await direito.pressionar(ponto, Date.now());
      await direito.soltar(ponto, Date.now(), "pointerup");
      expect(exclusoes()).toBe(0);
      await dedo.soltar(ponto, Date.now());
      await conferir();
    });

    for (const [nome, desfecho] of [
      ["Voltar", "fecha a pergunta"],
      ["Excluir conversa", "exclui"],
    ] as const)
      test(`a tecnologia assistiva aciona ${nome} depois do duplo barrado, e ${desfecho}`, async ({
        page,
      }) => {
        const { ponto, ponteiro, exclusoes } = await abrirNoLugar(page, "touch");
        const primeiro = Date.now();
        await ponteiro.clicar(ponto, primeiro);
        await expect(voltar(page)).toBeFocused();
        await ponteiro.clicar(ponto, primeiro + 180);
        await expect(confirmar(page)).toHaveText("Excluir conversa");
        // Assim é a ativação pelo leitor de tela no Firefox: com contagem, e sem ponteiro nenhum.
        await dialogo(page)
          .getByRole("button", { name: nome })
          .evaluate((no) => {
            const como = { bubbles: true, cancelable: true, detail: 1, pointerId: -1, pointerType: "" };
            no.dispatchEvent(new PointerEvent("click", como));
          });
        await expect(dialogo(page)).toHaveCount(0);
        const exclui = nome === "Excluir conversa";
        await expect(aviso(page, DE_BAIXO)).toBeVisible({ visible: exclui });
        expect(exclusoes()).toBe(exclui ? 1 : 0);
      });

    for (const [nome, tipo] of [
      ["o mouse", "mouse"],
      ["a caneta", "pen"],
    ] as const)
      test(`${nome} escolhe ao arrastar desde Opções e soltar, e clica de novo`, async ({ page }) => {
        const { ponto, ponteiro, conferir } = await abrirNoLugar(page, tipo);
        await page.keyboard.press("Escape");
        const inicio = Date.now();
        await ponteiro.arrastar(await meioDe(opcoes(page)), ponto, inicio);
        await ponteiro.soltar(ponto, inicio, "pointerup");
        await expect(voltar(page)).toBeFocused();
        await ponteiro.clicar(ponto, inicio + 90);
        await conferir();
      });

    test("o dedo que arrasta desde Opções rola a lista, e não escolhe nada", async ({ page }) => {
      const { ponto, ponteiro } = await abrirNoLugar(page, "touch");
      await page.keyboard.press("Escape");
      const de = await meioDe(opcoes(page));
      await ponteiro.arrastar(de, ponto, Date.now());
      await expect.poll(async () => (await opcoes(page).boundingBox())!.y).toBeGreaterThan(de.y);
      await ponteiro.soltar(ponto, Date.now(), "touchend");
      await expect(dialogo(page)).toHaveCount(0);
    });

    test("escolhida pelo teclado, o toque seguinte já a responde", async ({ page }) => {
      const { ponto, ponteiro } = await abrirNoLugar(page, "touch");
      await page.keyboard.press("End");
      await page.keyboard.press("Enter");
      await expect(voltar(page)).toBeFocused();
      await ponteiro.clicar(ponto, Date.now());
      await expect(aviso(page, DE_BAIXO)).toBeVisible();
    });
  });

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
    const { x, y, width, height } = (await voltar(page).boundingBox())!;
    for (let toque = 0; toque < 2; toque += 1) await page.touchscreen.tap(x + width / 2, y + height / 2);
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
