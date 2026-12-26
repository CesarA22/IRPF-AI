import { expect, test, type Page } from "@playwright/test";
import { ID_DEMO } from "../mocks/dados.ts";
import type { ConversaExcluida, PaginaConversas } from "../src/lib/api/tipos.ts";
import {
  abreSemSessao,
  abrirConversa,
  criarLink,
  emCameraLenta,
  entrar,
  porOndePassa,
  quemDiz,
  segurarRespostas,
  semPrazoNosAvisos,
  violacoes,
} from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const OUTRA = "Cálculo do imposto devido";
const TERCEIRA = "Pendências do dossiê CT-001";
const QUARTA = "Documentos exigidos para imóvel";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas" });
const linkDe = (page: Page, nome = NOME) => lista(page).getByRole("link", { name: nome });
const dialogo = (page: Page) => page.getByRole("alertdialog", { name: "Excluir a conversa?" });
const aviso = (page: Page, nome = NOME) => page.getByRole("group", { name: `Conversa excluída. ${nome}` });
const desfazerDa = (page: Page, nome: string) => aviso(page, nome).getByRole("button", { name: "Desfazer" });
const titulo = (page: Page) => page.getByRole("heading", { level: 1 });

const confirmar = (page: Page) => dialogo(page).getByRole("button", { name: "Excluir conversa" });
const voltar = (page: Page) => dialogo(page).getByRole("button", { name: "Voltar" });
const DA_CONVERSA = `**/api/v1/conversas/${ID_DEMO}`;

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
      await desfazerDa(page, NOME).click();
      await expect(linkDe(page)).toBeFocused();
      await expect.poll(() => doAviso!.evaluate((no) => getComputedStyle(no).opacity)).toBe("0");
      const cliques = await page.evaluateHandle(() => {
        const alvos: boolean[] = [];
        addEventListener("click", ({ target }) => alvos.push((target as Element).closest("nav") !== null));
        return alvos;
      });
      await page.mouse.down();
      await page.mouse.up();
      expect(await cliques.jsonValue()).toEqual([false]);
      expect(await altura()).toBeLessThan(inteira);
      // Quando o ponteiro sai dali, a lista ocupa o espaço.
      await page.mouse.move(900, 400);
      await expect.poll(altura).toBe(inteira);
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
    for (const [status, acao, depois] of [
      [503, "Desfazer", "Tentar de novo"],
      [404, "Tentar de novo", "Fechar"],
    ] as const) {
      const soltar = await segurarODesfazer(page, status);
      await unico.getByRole("button", { name: acao }).tap();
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
      await page.keyboard.press("Tab");
      await expect(sair).toBeFocused();
      expect(await violacoes(page)).toEqual([]);

      await arrastar(page, 600);
      await expect(desfazerDa(page, QUARTA)).toBeInViewport({ ratio: 1 });
      await desfazerDa(page, QUARTA).tap();
      await expect(linkDe(page, QUARTA)).toBeFocused();
      await expect(linkDe(page, QUARTA)).toBeInViewport({ ratio: 1 });
      await arrastar(page, -600);
      await expect(desfazerDa(page, NOME)).toBeInViewport({ ratio: 1 });
      await desfazerDa(page, NOME).tap();
      // Esta volta com o grupo dela, que tinha ficado sem nenhuma.
      await expect(linkDe(page)).toBeFocused();
      await expect(linkDe(page)).toBeInViewport({ ratio: 1 });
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
