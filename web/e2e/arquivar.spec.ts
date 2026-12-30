import { expect, test, type Locator, type Page } from "@playwright/test";
import { conversasDeExemplo, ID_DEMO, ID_ERRO } from "../mocks/dados.ts";
import { AGORA } from "../playwright.config.ts";
import { TOQUE_DUPLO_MS } from "../src/lib/toque-duplo.ts";
import {
  abrirConversa,
  caixaDe,
  comAnel,
  emCameraLenta,
  entrar,
  meioDe,
  pontoDosDois,
  porOndePassa,
  quemDiz,
  segurarRespostas,
  semPrazoNosAvisos,
  usarPonteiro,
  violacoes,
} from "./apoio.ts";

const NOME = "Tipos de ativo por contribuinte";
const VIZINHA = "Cálculo do imposto devido";
const TERCEIRA = "Pendências do dossiê CT-001";
const ANTIGA = "Carnê-leão de aluguéis";
const DO_MEIO = "Itens sem documento em CT-004";
const ULTIMA = "Dependentes e pensão alimentícia";
const lista = (page: Page) => page.getByRole("navigation", { name: "Conversas", exact: true });
const arquivadas = (page: Page) => page.getByRole("navigation", { name: "Conversas arquivadas" });
/** O aviso desta conversa, com o que ele diz dela. */
const aviso = (page: Page, nome = NOME, texto = "Conversa arquivada.") =>
  page.getByRole("group", { name: `${texto} ${nome}` });
const marca = (page: Page) => page.getByRole("banner").getByText("Arquivada", { exact: true });
const abrirArquivadas = (page: Page) => page.getByRole("button", { name: "Arquivadas", exact: true });

/** Pelo mouse, no menu de uma conversa. */
async function escolher(page: Page, nome: string, acao: string) {
  await page.getByRole("link", { name: nome }).hover();
  await page.getByRole("button", { name: `Opções de ${nome}` }).click();
  await page.getByRole("menuitem", { name: acao, exact: true }).click();
}

/** O que se pede para mudar uma conversa, na ordem. */
function anotarMudancas(page: Page): string[] {
  const pedidos: string[] = [];
  page.on("request", (pedido) => {
    if (pedido.method() === "PATCH") pedidos.push(pedido.postData()!);
  });
  return pedidos;
}
/** Um pedido à API com a sessão desta página, sem a tela participar: o que outra aba faria. */
async function pedirDeFora(page: Page, metodo: "delete" | "patch" | "post", conversa: string, data?: object) {
  const { csrf_token } = (await (await page.request.get("/api/v1/sessao")).json()) as { csrf_token: string };
  const headers = { "X-CSRF-Token": csrf_token };
  const resposta = await page.request[metodo](`/api/v1/conversas/${conversa}`, { headers, data });
  expect(resposta.ok()).toBe(true);
}
const ARQUIVAR = '{"arquivada":true}';
const DESARQUIVAR = '{"arquivada":false}';

/** As próximas `quantas` respostas sobre uma conversa chegam à tela juntas, antes de ela se redesenhar. */
async function juntarRespostas(page: Page, quantas: number): Promise<void> {
  await page.evaluate((total) => {
    const ler = Response.prototype.json;
    const juntas = Promise.withResolvers<void>();
    let faltam = total;
    Response.prototype.json = async function (this: Response) {
      const dados: unknown = await ler.call(this);
      if (new URL(this.url).pathname === "/api/v1/conversas") return dados;
      if (--faltam === 0) juntas.resolve();
      await juntas.promise;
      return dados;
    };
  }, quantas);
}

/** Pelo teclado, a partir da conversa na lista. */
async function arquivarPeloTeclado(page: Page) {
  await lista(page).getByRole("link", { name: NOME }).focus();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("menuitem", { name: "Arquivar" })).toBeFocused();
  await page.keyboard.press("Enter");
}

test.describe("arquivar a conversa", () => {
  test("pelo teclado: o foco vai para o aviso, e desfazer a devolve com ele", async ({ page }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    const link = lista(page).getByRole("link", { name: NOME });
    await arquivarPeloTeclado(page);
    await expect(aviso(page)).toBeFocused();
    expect(await aviso(page).evaluate(comAnel)).toBe(true);
    await expect(link).toHaveCount(0);
    await expect(marca(page)).toBeVisible();
    expect(await violacoes(page)).toEqual([]);

    await page.keyboard.press("Tab");
    await expect(aviso(page).getByRole("button", { name: "Desfazer" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(link).toBeFocused();
    await expect(aviso(page)).toHaveCount(0);
    await expect(marca(page)).toHaveCount(0);
  });

  test("pelo mouse, e de volta pela lista das arquivadas, também depois de recarregar", async ({ page }) => {
    await entrar(page);
    await page.reload();
    await escolher(page, NOME, "Arquivar");
    await expect(aviso(page)).toBeVisible();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    // O foco está na lista, e só o teclado vê o anel dele.
    await expect(lista(page)).toBeFocused();
    expect(await lista(page).evaluate(comAnel)).toBe(false);

    await page.reload();
    await expect(lista(page).getByRole("link", { name: VIZINHA })).toBeVisible();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await abrirArquivadas(page).click();
    await expect(arquivadas(page)).toBeFocused();
    await expect(arquivadas(page).getByRole("link")).toHaveText([NOME, ANTIGA, /^Conferência/]);
    expect(await violacoes(page)).toEqual([]);

    await arquivadas(page).getByRole("link", { name: NOME }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(NOME);
    await expect(marca(page)).toBeVisible();
    await escolher(page, NOME, "Desarquivar");
    await expect(aviso(page, NOME, "Conversa desarquivada.")).toBeVisible();
    await expect(arquivadas(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await expect(marca(page)).toHaveCount(0);

    await page.getByRole("button", { name: "Voltar para as conversas" }).click();
    await expect(abrirArquivadas(page)).toBeFocused();
    const deHoje = lista(page).getByRole("region", { name: "Hoje" }).getByRole("link");
    await expect(deHoje.first()).toHaveText(NOME);
    // Desfeito daqui, ela sai desta lista, e o foco não sai com ela.
    await page.getByRole("button", { name: "Desfazer" }).click();
    await expect(lista(page)).toBeFocused();
    await expect(deHoje).toHaveText([VIZINHA, /^Pendências/]);
  });

  test("a página e a lista lidas antes, que chegam depois, não a mostram como era", async ({ page }) => {
    await entrar(page);
    // A API já respondeu aos dois pedidos. Só a entrega ao navegador atrasa.
    const pagina = await segurarRespostas(page, (url) => url.pathname === `/conversas/${ID_DEMO}`);
    await lista(page).getByRole("link", { name: NOME }).click();
    await pagina.lida;
    const releitura = await segurarRespostas(page, (url) => url.pathname === "/api/v1/conversas");
    // Arquivar outra conversa pede a releitura da lista.
    await escolher(page, VIZINHA, "Arquivar");
    await expect(aviso(page, VIZINHA)).toBeVisible();
    await releitura.lida;

    await escolher(page, NOME, "Arquivar");
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    const entregue = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/conversas");
    pagina.soltar();
    releitura.soltar();
    expect(await (await entregue).text()).toContain(ID_DEMO);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(NOME);
    await expect(marca(page)).toBeVisible();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
  });

  test("a última da página carregada volta ao lugar na hora, e a página dela ganha a marca", async ({
    page,
  }) => {
    // A primeira página termina nela, e a lista tem outras.
    await page.addInitScript(() => {
      const pedir = globalThis.fetch;
      globalThis.fetch = (url, opcoes) => pedir(String(url).replace("limite=30", "limite=3"), opcoes);
    });
    await entrar(page);
    const links = lista(page).getByRole("link");
    await expect(links).toHaveText([NOME, VIZINHA, TERCEIRA]);
    const pagina = await segurarRespostas(page, (url) => url.pathname === `/conversas/${ID_ERRO}`);
    await links.last().click();
    await pagina.lida;
    const daLista = (url: URL) => url.pathname === "/api/v1/conversas";
    let releitura = await segurarRespostas(page, daLista);
    await escolher(page, TERCEIRA, "Arquivar");
    await releitura.lida;
    await expect(links).toHaveText([NOME, VIZINHA]);

    // A lista ainda não foi relida. A que vem depois só chega com a releitura, e a que saiu não espera por ela.
    await aviso(page, TERCEIRA).getByRole("button", { name: "Desfazer" }).click();
    await expect(links.last()).toBeFocused();
    await expect(links).toHaveText([NOME, VIZINHA, TERCEIRA]);
    releitura.soltar();
    await expect(aviso(page, TERCEIRA)).toHaveCount(0);

    releitura = await segurarRespostas(page, daLista);
    await escolher(page, TERCEIRA, "Arquivar");
    await releitura.lida;
    pagina.soltar();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(TERCEIRA);
    await expect(marca(page)).toBeVisible();
    releitura.soltar();
    await expect(links).toHaveText([NOME, VIZINHA, "Ranking de complexidade dos dossiês"]);
    await expect(marca(page)).toBeVisible();
  });

  test("renomeada com o arquivamento no ar: a resposta dele não traz o nome de antes", async ({ page }) => {
    const NOVO = "Título confirmado";
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    const processada = Promise.withResolvers<void>();
    const solta = Promise.withResolvers<void>();
    await page.route(`**/api/v1/conversas/${ID_DEMO}`, async (rota) => {
      const pedido = rota.request();
      // Nenhuma releitura acerta o que ficar errado na tela.
      if (pedido.method() === "GET") return rota.fulfill({ status: 503 });
      if (pedido.postData() !== ARQUIVAR) return rota.continue();
      const resposta = await rota.fetch();
      processada.resolve();
      await solta.promise;
      await rota.fulfill({ response: resposta });
    });
    await escolher(page, NOME, "Arquivar");
    await processada.promise;
    await escolher(page, NOME, "Renomear");
    await expect(page.getByRole("textbox", { name: "Nome da conversa" })).toBeFocused();
    await page.keyboard.type(NOVO);
    await page.keyboard.press("Enter");
    const titulo = page.getByRole("heading", { level: 1 });
    await expect(titulo).toHaveText(NOVO);
    const ditaPor = await quemDiz(page, `Conversa arquivada. Dá para desfazer no fim da lista. ${NOVO}`);
    solta.resolve();
    await expect(aviso(page, NOVO)).toBeVisible();
    await expect(marca(page)).toBeVisible();
    await expect(titulo).toHaveText(NOVO);
    expect(await ditaPor()).toEqual(["status"]);
    await abrirArquivadas(page).click();
    await expect(arquivadas(page).getByRole("link").first()).toHaveText(NOVO);
  });

  test("duas ao mesmo tempo: a que demora não move o aviso da outra debaixo do ponteiro", async ({
    page,
  }) => {
    await entrar(page);
    const api = await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${ID_DEMO}`);
    await escolher(page, NOME, "Arquivar");
    await api.lida;
    await escolher(page, VIZINHA, "Arquivar");
    const desfazer = (nome: string) => aviso(page, nome).getByRole("button", { name: "Desfazer" });
    await desfazer(VIZINHA).hover();
    const antes = await desfazer(VIZINHA).boundingBox();
    api.soltar();
    await expect(aviso(page)).toBeVisible();
    expect(await desfazer(VIZINHA).boundingBox()).toEqual(antes);
    await desfazer(VIZINHA).click();
    await expect(lista(page).getByRole("link", { name: VIZINHA })).toBeFocused();
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await desfazer(NOME).click();
    await expect(lista(page).getByRole("link", { name: NOME })).toBeFocused();
  });

  for (const juntos of [false, true]) {
    const como = juntos ? "dois no mesmo desenho" : "um depois do outro";
    test(`com a pilha no limite dela, os que chegam não movem o que está sob o ponteiro: ${como}`, async ({
      page,
    }) => {
      await semPrazoNosAvisos(page);
      await page.setViewportSize({ width: 1366, height: 560 });
      await entrar(page);
      const outras = [TERCEIRA, "Documentos exigidos para imóvel"];
      const idDa = (nome: string) => conversasDeExemplo(new Date(AGORA)).find((c) => c.titulo === nome)!.id;
      const presas = [];
      for (const nome of outras) {
        presas.push(
          await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${idDa(nome)}`),
        );
        await escolher(page, nome, "Arquivar");
        await presas.at(-1)!.lida;
      }
      for (const nome of [NOME, VIZINHA]) {
        await escolher(page, nome, "Arquivar");
        await expect(aviso(page, nome)).toBeVisible();
      }
      const alvo = aviso(page, NOME).getByRole("button", { name: "Desfazer" });
      await alvo.hover();
      const lugares = await porOndePassa(alvo);
      if (juntos) await juntarRespostas(page, outras.length);
      for (const [n, nome] of outras.entries()) {
        presas[n]!.soltar();
        if (!juntos) await expect(aviso(page, nome)).toBeAttached();
      }
      for (const nome of outras) await expect(aviso(page, nome)).toBeAttached();
      const pilha = aviso(page, NOME).locator("../..");
      expect(await pilha.evaluate((no) => no.scrollHeight - no.clientHeight)).toBeGreaterThan(72);
      expect(await lugares()).toHaveLength(1);
      await page.mouse.down();
      await page.mouse.up();
      await expect(lista(page).getByRole("link", { name: NOME })).toBeFocused();
    });
  }

  test("o menu da própria linha está aberto quando a resposta chega: o foco vai para o aviso", async ({
    page,
  }) => {
    await entrar(page);
    const api = await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${ID_DEMO}`);
    await arquivarPeloTeclado(page);
    await api.lida;
    await expect(page.getByRole("button", { name: `Opções de ${NOME}` })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: "Renomear" })).toBeFocused();
    api.soltar();
    await expect(aviso(page)).toBeFocused();
    await expect(page.getByRole("menu")).toHaveCount(0);
    // O menu que fecha devolve o foco a quem o abriu, e a linha dele já saiu.
    await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
    await expect(aviso(page)).toBeFocused();
  });
});

test.describe("a página que o navegador lê pela primeira vez, com a leitura no ar desde antes da mudança", () => {
  const ID_ANTIGA = conversasDeExemplo(new Date(AGORA)).find(({ titulo }) => titulo === ANTIGA)!.id;

  for (const { caso, id, nome, acao, dito, naoDito, marcada } of [
    {
      caso: "arquivada",
      id: ID_DEMO,
      nome: NOME,
      acao: "Arquivar",
      dito: "Conversa arquivada.",
      naoDito: "Arquivamento não confirmado.",
      marcada: true,
    },
    {
      caso: "desarquivada",
      id: ID_ANTIGA,
      nome: ANTIGA,
      acao: "Desarquivar",
      dito: "Conversa desarquivada.",
      naoDito: "Desarquivamento não confirmado.",
      marcada: false,
    },
  ])
    for (const confirmada of [true, false]) {
      const titulo = confirmada
        ? `${caso}: a leitura que chega depois não desfaz a mudança, e a página é relida`
        : `${caso}, sem a confirmação chegar: a página é relida, e mostra o que a API fez`;
      test(titulo, async ({ page }) => {
        await entrar(page);
        if (!marcada) await abrirArquivadas(page).click();
        const naLista = (marcada ? lista : arquivadas)(page).getByRole("link", { name: nome });
        await expect(naLista).toBeVisible();

        // O servidor não consegue ler a conversa para a página: para a API, ela está excluída nessa hora.
        await pedirDeFora(page, "delete", id);
        const [pedida, voltou, lida, solta] = [0, 1, 2, 3].map(() => Promise.withResolvers<void>()) as [
          PromiseWithResolvers<void>,
          PromiseWithResolvers<void>,
          PromiseWithResolvers<void>,
          PromiseWithResolvers<void>,
        ];
        const leituras: string[] = [];
        const entregues: string[] = [];
        page.on("response", (resposta) => {
          const daPagina = new URL(resposta.url()).pathname === `/api/v1/conversas/${id}`;
          if (daPagina && resposta.request().method() === "GET") entregues.push("entregue");
        });
        await page.route(`**/api/v1/conversas/${id}`, async (rota) => {
          const metodo = rota.request().method();
          if (metodo === "PATCH" && !confirmada) {
            // A API faz a mudança, e a resposta se perde no caminho.
            await rota.fetch();
            const error = { code: "api_indisponivel", message: "Indisponível." };
            return rota.fulfill({ status: 502, json: { error } });
          }
          if (metodo !== "GET") return rota.continue();
          if (leituras.push("pedida") > 1) return rota.continue();
          pedida.resolve();
          // A conversa volta, e a API responde a esta leitura antes da mudança. Só a entrega atrasa.
          await voltou.promise;
          const resposta = await rota.fetch();
          lida.resolve();
          await solta.promise;
          await rota.fulfill({ response: resposta });
        });
        await naLista.click();
        await pedida.promise;
        await pedirDeFora(page, "post", `${id}/restaurar`);
        voltou.resolve();
        await lida.promise;

        const relida = page.waitForResponse(
          (r) => r.request().method() === "GET" && new URL(r.url()).pathname === "/api/v1/conversas",
        );
        await escolher(page, nome, acao);
        await expect(aviso(page, nome, confirmada ? dito : naoDito)).toBeVisible();
        await relida;
        expect(leituras).toHaveLength(1);

        solta.resolve();
        await expect(page.getByRole("heading", { level: 1 })).toHaveText(nome);
        // Confirmada, a mudança já está na página quando a leitura chega.
        if (confirmada) expect(await marca(page).count()).toBe(marcada ? 1 : 0);
        // A leitura saiu antes da mudança: outra sai, e o que ela traz é o que a API tem.
        await expect.poll(() => entregues.length).toBe(2);
        await expect(marca(page)).toHaveCount(marcada ? 1 : 0);
        expect(leituras).toHaveLength(2);
      });
    }
});

test.describe("o nome que outra aba deu, e que só a lista já tem", () => {
  const NOVO = "Título confirmado em outra aba";
  const daLista = (url: URL) => url.pathname === "/api/v1/conversas";

  for (const deixada of [true, false]) {
    const qual = deixada ? "que a pessoa visitou e deixou" : "aberta, que ainda não foi relida";
    test(`a página ${qual} não dá o nome de antes ao aviso, ao que se ouve, nem à linha que volta`, async ({
      page,
    }) => {
      await entrar(page);
      await lista(page).getByRole("link", { name: NOME }).click();
      const titulo = page.getByRole("heading", { level: 1 });
      await expect(titulo).toHaveText(NOME);
      if (deixada) {
        await page.keyboard.press("Control+Shift+O");
        await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).toBeVisible();
      }
      await pedirDeFora(page, "patch", ID_DEMO, { titulo: NOVO });
      // Outra conversa sai, e a lista relida traz o nome novo. A página, ninguém relê.
      await escolher(page, VIZINHA, "Arquivar");
      await expect(lista(page).getByRole("link", { name: NOVO })).toBeVisible();
      if (!deixada) await expect(titulo).toHaveText(NOME);
      // Daqui em diante, nenhuma releitura da página acerta o que ficar errado.
      await page.route(`**/api/v1/conversas/${ID_DEMO}`, (rota) =>
        rota.request().method() === "GET" ? rota.fulfill({ status: 503 }) : rota.continue(),
      );

      const naIda = await quemDiz(page, `Conversa arquivada. Dá para desfazer no fim da lista. ${NOVO}`);
      const comONomeDeAntes = await quemDiz(page, NOME);
      await escolher(page, NOVO, "Arquivar");
      await expect(aviso(page, NOVO)).toBeVisible();
      await expect(lista(page).getByRole("link", { name: NOVO })).toHaveCount(0);
      expect(await naIda()).toEqual(["status"]);
      await expect(aviso(page, NOVO)).toBeVisible();

      // A lista não é relida a tempo: a linha volta com o que a API confirma.
      const releitura = await segurarRespostas(page, daLista);
      const naVolta = await quemDiz(page, `Conversa desarquivada. ${NOVO}`);
      await aviso(page, NOVO).getByRole("button", { name: "Desfazer" }).click();
      await releitura.lida;
      await expect(lista(page).getByRole("link", { name: NOVO })).toBeVisible();
      await expect(lista(page).getByRole("link", { name: NOME })).toHaveCount(0);
      expect(await naVolta()).toEqual(["status"]);
      expect(await comONomeDeAntes()).toEqual([]);
      releitura.soltar();
      // Nenhuma resposta retida fica a caminho quando o teste acaba.
      await page.unrouteAll({ behavior: "wait" });
    });
  }

  // O roteiro do review da rodada 3, com as duas entregas retidas, e os dois controles dele.
  for (const { quando, deixada, terceira } of [
    { quando: "a linha sai da lista antes, com a página aberta", deixada: false, terceira: true },
    { quando: "controle, com a linha ainda na lista", deixada: false, terceira: false },
    { quando: "controle, com a página que a pessoa deixou", deixada: true, terceira: true },
  ]) {
    test(`a confirmação do arquivamento demora, ${quando}: o aviso e o que se ouve levam o nome da linha`, async ({
      page,
    }) => {
      await semPrazoNosAvisos(page);
      await entrar(page);
      await lista(page).getByRole("link", { name: NOME }).click();
      const titulo = page.getByRole("heading", { level: 1 });
      await expect(titulo).toHaveText(NOME);
      if (deixada) {
        await page.keyboard.press("Control+Shift+O");
        await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).toBeVisible();
      }
      await pedirDeFora(page, "patch", ID_DEMO, { titulo: NOVO });
      await escolher(page, VIZINHA, "Arquivar");
      await expect(lista(page).getByRole("link", { name: NOVO })).toBeVisible();
      if (!deixada) await expect(titulo).toHaveText(NOME);

      // A API arquiva e responde à releitura da página na hora. Só as duas entregas esperam.
      const [feito, soltaOPatch, relida, soltaALeitura] = [0, 1, 2, 3].map(() =>
        Promise.withResolvers<void>(),
      ) as [
        PromiseWithResolvers<void>,
        PromiseWithResolvers<void>,
        PromiseWithResolvers<void>,
        PromiseWithResolvers<void>,
      ];
      await page.route(`**/api/v1/conversas/${ID_DEMO}`, async (rota) => {
        const resposta = await rota.fetch();
        if (rota.request().method() === "PATCH") {
          feito.resolve();
          await soltaOPatch.promise;
        } else {
          relida.resolve();
          await soltaALeitura.promise;
        }
        await rota.fulfill({ response: resposta });
      });
      const naIda = await quemDiz(page, `Conversa arquivada. Dá para desfazer no fim da lista. ${NOVO}`);
      const comONomeDeAntes = await quemDiz(page, NOME);
      await escolher(page, NOVO, "Arquivar");
      await feito.promise;
      if (terceira) {
        // Outra conversa sai, e a lista relida já não traz esta.
        await escolher(page, TERCEIRA, "Arquivar");
        await expect(aviso(page, TERCEIRA)).toBeVisible();
        await expect(lista(page).getByRole("link", { name: NOVO })).toHaveCount(0);
      }

      soltaOPatch.resolve();
      await expect(aviso(page, NOVO)).toBeVisible();
      await expect.poll(naIda).toEqual(["status"]);
      await expect(aviso(page, NOME)).toHaveCount(0);
      expect(await comONomeDeAntes()).toEqual([]);
      if (!deixada) {
        // A página ainda não foi relida: o nome de antes só está no título dela.
        await relida.promise;
        await expect(titulo).toHaveText(NOME);
      }
      soltaALeitura.resolve();
      if (!deixada) await expect(titulo).toHaveText(NOVO);
      await expect(aviso(page, NOVO)).toBeVisible();
      expect(await naIda()).toEqual(["status"]);
      expect(await comONomeDeAntes()).toEqual([]);
      await page.unrouteAll({ behavior: "wait" });
    });
  }
});

test.describe("a janela muda de largura", () => {
  test.use({ viewport: { width: 800, height: 800 } });
  const DESKTOP = { width: 1330, height: 800 };
  const abrirMenu = (page: Page) => page.getByRole("button", { name: "Abrir menu" }).click();

  /** Arquiva pelo menu, e a janela alarga antes de a resposta chegar. */
  async function alargarComOPedidoNoAr(page: Page, arquivar: () => Promise<void>) {
    const api = await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${ID_DEMO}`);
    await abrirMenu(page);
    await arquivar();
    await api.lida;
    await page.setViewportSize(DESKTOP);
    await expect(page.getByRole("dialog", { name: "Menu" })).toHaveCount(0);
    const linha = lista(page).getByRole("listitem").filter({ hasText: NOME });
    await expect(linha).toHaveAttribute("aria-busy", "true");
    api.soltar();
    await expect(aviso(page).getByRole("button", { name: "Desfazer" })).toBeInViewport({ ratio: 1 });
    await expect(linha).toHaveCount(0);
  }

  test("com o pedido no ar: um aviso só, dito uma vez, com o desfazer na barra", async ({ page }) => {
    await entrar(page);
    const ditaPor = await quemDiz(page, "Conversa arquivada.");
    await alargarComOPedidoNoAr(page, () => escolher(page, NOME, "Arquivar"));
    expect(await ditaPor()).toEqual(["status"]);
  });

  test("com o pedido no ar, pelo teclado: o foco que o menu levou vai para o aviso", async ({ page }) => {
    await entrar(page);
    await alargarComOPedidoNoAr(page, () => arquivarPeloTeclado(page));
    await expect(aviso(page)).toBeFocused();
  });

  test("o menu fecha com o pedido no ar: a resposta que chega enquanto ele sai é dita uma vez", async ({
    page,
  }) => {
    await entrar(page);
    const ditaPor = await quemDiz(page, `Conversa arquivada. Dá para desfazer no fim da lista. ${NOME}`);
    const api = await segurarRespostas(page, (url) => url.pathname === `/api/v1/conversas/${ID_DEMO}`);
    await abrirMenu(page);
    await arquivarPeloTeclado(page);
    await api.lida;
    const noRitmoNormal = await emCameraLenta(page);
    await page.keyboard.press("Escape");
    const menu = page.locator('[role="dialog"][data-state="closed"]');
    await expect(menu).toBeAttached();
    api.soltar();
    await expect(menu.locator("[data-aviso]")).toBeAttached();
    await expect.poll(ditaPor).toEqual(["status"]);
    await expect(page.locator("body")).toBeFocused();
    await noRitmoNormal();
    await expect(menu).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Abrir menu" })).toBeFocused();

    await page.keyboard.press("Enter");
    await expect(aviso(page).getByRole("button", { name: "Desfazer" })).toBeInViewport({ ratio: 1 });
    expect(await ditaPor()).toEqual(["status"]);
  });
});

for (const { onde, uso } of [
  { onde: "no computador", uso: { viewport: { width: 1366, height: 700 }, hasTouch: false } },
  { onde: "no celular", uso: { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true } },
]) {
  test.describe(`o clique duplo onde a ação muda, ${onde}`, () => {
    test.use(uso);
    // No celular não há mouse: o que um clique deixasse ali seguraria o lugar dos avisos.
    const apertar = (alvo: Locator) => (uso.hasTouch ? alvo.tap() : alvo.click());

    test("o Desfazer entra debaixo do Arquivar: o segundo não desfaz, e meio segundo depois o mesmo ponto desfaz", async ({
      page,
    }) => {
      const pedidos = anotarMudancas(page);
      await semPrazoNosAvisos(page);
      await entrar(page);
      if (uso.hasTouch) await page.getByRole("button", { name: "Abrir menu" }).tap();
      const opcoes = (nome: string) => page.getByRole("button", { name: `Opções de ${nome}` });
      const arquivar = page.getByRole("menuitem", { name: "Arquivar", exact: true });
      const desfazer = (nome: string) => aviso(page, nome).getByRole("button", { name: "Desfazer" });

      // O aviso conta do pé da janela, e a lista, do alto: há uma altura em que um aparece no lugar do outro. O
      // menu abre pelo teclado: para clicar, o Playwright pode rolar a lista.
      await apertar(opcoes(NOME));
      await apertar(arquivar);
      const alvo = await caixaDe(desfazer(NOME));
      await desfazer(NOME).press("Enter");
      await expect(lista(page).getByRole("link", { name: NOME })).toBeFocused();
      await opcoes(DO_MEIO).press("Enter");
      const falta = Math.round((await meioDe(arquivar)).y - alvo.y - alvo.height / 2);
      await page.keyboard.press("Escape");
      await page.setViewportSize({ ...uso.viewport, height: uso.viewport.height + falta });
      await opcoes(DO_MEIO).press("Enter");
      const ponto = pontoDosDois(await caixaDe(arquivar), { ...alvo, y: alvo.y + falta });
      pedidos.length = 0;

      const ponteiro = await usarPonteiro(page, uso.hasTouch ? "touch" : "mouse");
      const primeiro = Date.now();
      await ponteiro.clicar(ponto, primeiro);
      await expect(desfazer(DO_MEIO)).toBeVisible();
      await ponteiro.clicar(ponto, primeiro + 330);
      // Se este desfizesse, o botão já diria "Desfazendo…".
      await expect(desfazer(DO_MEIO)).toBeVisible();
      await ponteiro.clicar(ponto, primeiro + 2 * TOQUE_DUPLO_MS);
      // Primeiro o pedido: a linha que sai da lista ainda está à vista por um instante.
      await expect.poll(() => pedidos).toEqual([ARQUIVAR, DESARQUIVAR]);
      await expect(lista(page).getByRole("link", { name: DO_MEIO })).toBeVisible();
    });

    test("o Tentar de novo vira Desfazer: o segundo não desfaz, e o gesto que vem depois desfaz", async ({
      page,
    }) => {
      const pedidos = anotarMudancas(page);
      await semPrazoNosAvisos(page);
      await entrar(page);
      if (uso.hasTouch) await page.getByRole("button", { name: "Abrir menu" }).tap();
      await page.route("**/api/v1/conversas/*", (rota) => rota.fulfill({ status: 503 }), { times: 1 });
      await apertar(page.getByRole("button", { name: `Opções de ${NOME}` }));
      await apertar(page.getByRole("menuitem", { name: "Arquivar", exact: true }));
      const acao = (nome: string) => page.getByRole("group").getByRole("button", { name: nome });
      const ponto = await meioDe(acao("Tentar de novo"));
      const ponteiro = await usarPonteiro(page, uso.hasTouch ? "touch" : "mouse");
      const agora = Date.now();
      await ponteiro.clicar(ponto, agora);
      await expect(acao("Desfazer")).toBeVisible();
      await ponteiro.clicar(ponto, agora + 175);
      // Se este desfizesse, o botão já diria "Desfazendo…".
      await expect(acao("Desfazer")).toBeVisible();
      expect(pedidos).toEqual([ARQUIVAR, ARQUIVAR]);

      await ponteiro.clicar(ponto, agora + 2 * TOQUE_DUPLO_MS);
      await expect.poll(() => pedidos).toEqual([ARQUIVAR, ARQUIVAR, DESARQUIVAR]);
      await expect(lista(page).getByRole("link", { name: NOME })).toBeVisible();
    });
  });
}

test.describe("no celular", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  async function escolherComODedo(page: Page, nome: string, acao: string) {
    await page.getByRole("button", { name: `Opções de ${nome}` }).tap();
    const item = page.getByRole("menuitem", { name: acao, exact: true });
    expect((await caixaDe(item)).height).toBeGreaterThanOrEqual(40);
    await item.tap();
  }

  test("o Desfazer some, e a lista ocupa o lugar dele: o segundo toque não é da conversa que ficou ali", async ({
    page,
  }) => {
    await semPrazoNosAvisos(page);
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await escolherComODedo(page, ULTIMA, "Arquivar");
    const ponto = await meioDe(aviso(page, ULTIMA).getByRole("button", { name: "Desfazer" }));
    const dedo = await usarPonteiro(page, "touch");
    const primeiro = Date.now();
    await dedo.clicar(ponto, primeiro);
    const naLista = ({ x, y }: typeof ponto) => !!document.elementFromPoint(x, y)?.closest("nav");
    await expect.poll(() => page.evaluate(naLista, ponto)).toBe(true);
    const toques = await page.evaluateHandle(() => {
      const alvos: boolean[] = [];
      addEventListener("click", ({ target }) => alvos.push((target as Element).closest("nav") !== null));
      return alvos;
    });
    await dedo.clicar(ponto, primeiro + 175);
    expect(await toques.jsonValue()).toEqual([]);
    await dedo.clicar(ponto, primeiro + 2 * TOQUE_DUPLO_MS);
    expect(await toques.jsonValue()).toEqual([true]);
  });

  test("arquivar, desfazer e desarquivar com o dedo, sem sair do menu", async ({ page }) => {
    await semPrazoNosAvisos(page);
    await entrar(page);
    await page.getByRole("button", { name: "Abrir menu" }).tap();
    await escolherComODedo(page, NOME, "Arquivar");
    const desfazer = aviso(page).getByRole("button", { name: "Desfazer" });
    await expect(desfazer).toBeInViewport({ ratio: 1 });
    expect((await caixaDe(desfazer)).height).toBeGreaterThanOrEqual(40);
    await desfazer.tap();
    await expect(lista(page).getByRole("link", { name: NOME })).toBeInViewport({ ratio: 1 });

    await abrirArquivadas(page).tap();
    await escolherComODedo(page, ANTIGA, "Desarquivar");
    await expect(arquivadas(page).getByRole("link", { name: ANTIGA })).toHaveCount(0);
    await expect(aviso(page, ANTIGA, "Conversa desarquivada.")).toBeInViewport({ ratio: 1 });
    expect(await violacoes(page)).toEqual([]);
    await abrirArquivadas(page).tap();
    await expect(lista(page).getByRole("link", { name: ANTIGA })).toBeAttached();
  });
});
