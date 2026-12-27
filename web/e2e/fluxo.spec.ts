import { expect, test, type Page } from "@playwright/test";
import { ID_BASE_LEGAL, ID_COMPARTILHADA, ID_DEMO, respostaDaOrientacao } from "../mocks/dados.ts";
import { NOME_MOCK, SENHA_MOCK, USUARIO_MOCK } from "../mocks/handlers.ts";
import {
  abrirConversa,
  conferirCabecalhos,
  entrar,
  fixarRelogio,
  porOndePassa,
  segurarRespostas,
  violacoes,
} from "./apoio.ts";

const fontes = (page: Page) => page.getByRole("complementary", { name: "Fontes da resposta" });

// Um bloqueio da política de conteúdo, em qualquer teste, é falha: o navegador o registra no console.
const bloqueios = new WeakMap<Page, string[]>();
test.beforeEach(({ page }) => {
  const vistos: string[] = [];
  bloqueios.set(page, vistos);
  page.on("console", (mensagem) => {
    if (/Content Security Policy/i.test(mensagem.text())) vistos.push(mensagem.text());
  });
});
test.afterEach(({ page }) => {
  expect(bloqueios.get(page) ?? []).toEqual([]);
});

const nonceDe = (politica: string | undefined) => /'nonce-([^']+)'/.exec(politica ?? "")?.[1];

test.describe("cabeçalhos de segurança", () => {
  // `/` sem sessão é o redirecionamento ao login. O link público tem os dele em compartilhada.spec.ts.
  for (const caminho of ["/login", "/"]) {
    test(`${caminho} sem sessão responde com todos eles`, async ({ request }) => {
      conferirCabecalhos((await request.get(caminho, { maxRedirects: 0 })).headers());
    });
  }

  test("/ e a conversa, com sessão, também", async ({ page }) => {
    await entrar(page);
    conferirCabecalhos((await page.request.get("/")).headers());
    conferirCabecalhos((await page.request.get(`/conversas/${ID_DEMO}`)).headers());
  });

  test("o nonce muda a cada resposta e está em todos os scripts da página", async ({ request }) => {
    const [uma, outra] = [await request.get("/login"), await request.get("/login")];
    const nonce = nonceDe(uma.headers()["content-security-policy"]);
    expect(nonce).toBeTruthy();
    expect(nonceDe(outra.headers()["content-security-policy"])).not.toBe(nonce);

    const scripts = [...(await uma.text()).matchAll(/<script\b([^>]*)>/g)].map((achado) => achado[1] ?? "");
    expect(scripts.length).toBeGreaterThan(0);
    for (const atributos of scripts) expect(atributos).toContain(`nonce="${nonce}"`);
  });

  test("o repasse da API responde como dado: não carrega nada e não entra em frame", async ({ request }) => {
    const cabecalhos = (await request.get("/api/v1/sessao")).headers();
    expect(cabecalhos["content-security-policy"]).toBe("default-src 'none'; frame-ancestors 'none'");
    expect(cabecalhos["x-frame-options"]).toBe("DENY");
    expect(cabecalhos["x-content-type-options"]).toBe("nosniff");
    expect(cabecalhos["x-robots-tag"]).toBe("noindex, nofollow");
  });
});

test.describe("saúde", () => {
  test("/healthz responde 200 sem sessão, sem redirecionar e sem cache", async ({ request }) => {
    const resposta = await request.get("/healthz", { maxRedirects: 0 });
    expect(resposta.status()).toBe(200);
    expect(resposta.headers()["cache-control"]).toBe("no-store");
    expect(await resposta.json()).toEqual({ status: "ok" });
  });
});

test.describe("cursor", () => {
  test("o que responde ao clique mostra a mão, e o desabilitado mostra que não responde", async ({
    page,
  }) => {
    await fixarRelogio(page);
    await page.goto("/login");
    // Depois de a página ficar interativa, o botão do formulário está habilitado.
    await expect(page.getByRole("button", { name: "Entrar" })).toHaveCSS("cursor", "pointer");

    await entrar(page);
    const enviar = page.getByRole("button", { name: "Enviar pergunta" });
    await expect(enviar).toBeDisabled();
    await expect(enviar).toHaveCSS("cursor", "not-allowed");
    // O desabilitado recebe o ponteiro: sem isso, o cursor que aparece é o do que está atrás dele.
    await expect(enviar).not.toHaveCSS("pointer-events", "none");

    const exemplo = page.getByRole("button", { name: "Que documentos são exigidos para um imóvel?" });
    await expect(exemplo).toHaveCSS("cursor", "pointer");
    await exemplo.click();
    await expect(enviar).toBeEnabled();
    await expect(enviar).toHaveCSS("cursor", "pointer");

    await expect(page.getByRole("link", { name: "Tipos de ativo por contribuinte" })).toHaveCSS(
      "cursor",
      "pointer",
    );
    await expect(page.getByRole("button", { name: "Recolher barra lateral" })).toHaveCSS("cursor", "pointer");
    // Texto que não é clicável segue com o cursor de texto ou o padrão.
    await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).not.toHaveCSS(
      "cursor",
      "pointer",
    );
  });
});

test.describe("sessão", () => {
  test("sem sessão, o app leva ao login", async ({ page }) => {
    await page.goto(`/conversas/${ID_DEMO}`);
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole("heading", { name: "Entrar" })).toBeVisible();
  });

  test("login: recusa credencial errada, entra com a certa e sai", async ({ page }) => {
    await fixarRelogio(page);
    await page.goto("/login");
    const aviso = page.locator("form").getByRole("alert");
    await expect(aviso).toBeEmpty(); // na árvore de acessibilidade desde o começo
    await page.getByLabel("Usuário").fill(USUARIO_MOCK);
    await page.getByLabel("Senha").fill("errada");
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(aviso).toHaveText("Usuário ou senha incorretos.");
    expect(await violacoes(page)).toEqual([]);

    await page.getByLabel("Senha").fill(SENHA_MOCK);
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).toBeVisible();
    await expect(page.getByText(NOME_MOCK, { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Sair" }).click();
    await expect(page).toHaveURL(/\/login$/);
    expect((await page.request.get("/api/v1/sessao")).status()).toBe(401);
    await page.goto("/");
    await expect(page).toHaveURL(/\/login$/);
  });

  test("sem JavaScript, o envio do login nunca põe a senha na URL", async ({ page }) => {
    // O HTML chegou e os scripts não (rede lenta ou falha): a tela ainda não responde.
    await page.route("**/_next/static/**/*.js", (rota) => rota.abort());
    const urls: string[] = [];
    page.on("request", (pedido) => urls.push(pedido.url()));

    await page.goto("/login");
    const formulario = page.locator("form");
    await expect(formulario).toHaveAttribute("method", "post");
    await expect(page.getByRole("button", { name: "Entrar" })).toBeDisabled();

    // Com o botão desabilitado, o Enter no campo não envia nada.
    await page.getByLabel("Usuário").fill(USUARIO_MOCK);
    await page.getByLabel("Senha").fill(SENHA_MOCK);
    await page.getByLabel("Senha").press("Enter");
    await expect(page).toHaveURL(/\/login$/);

    // Mesmo que algo force o envio nativo, os campos vão no corpo, e não na URL.
    const envio = page.waitForRequest((pedido) => pedido.method() === "POST");
    await formulario.evaluate((form: HTMLFormElement) => form.submit());
    expect(new URL((await envio).url()).search).toBe("");
    expect(urls.filter((url) => url.includes(SENHA_MOCK) || url.includes("senha="))).toEqual([]);
  });

  test("se a saída falha, o app avisa e não finge que saiu; a nova tentativa conclui", async ({ page }) => {
    await entrar(page);
    await page.route("**/api/v1/sessao", (rota) =>
      rota.request().method() === "DELETE"
        ? rota.fulfill({
            status: 502,
            json: { error: { code: "api_indisponivel", message: "API indisponível." } },
          })
        : rota.fallback(),
    );

    await page.getByRole("button", { name: "Sair" }).click();
    const barra = page.getByRole("complementary", { name: "Barra lateral" });
    await expect(barra.getByText("Não foi possível sair")).toBeVisible();
    await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).toBeVisible();
    expect((await page.request.get("/api/v1/sessao")).status()).toBe(200);
    expect(await violacoes(page)).toEqual([]);

    await page.unroute("**/api/v1/sessao");
    await page.getByRole("button", { name: "Tentar de novo" }).click();
    await expect(page).toHaveURL(/\/login$/);
    expect((await page.request.get("/api/v1/sessao")).status()).toBe(401);
  });

  test("sessão vencida no meio do uso leva ao login", async ({ page, context }) => {
    await entrar(page);
    // O cookie continua lá, mas a API não o aceita mais (sessão de 12 h vencida ou revogada).
    await context.addCookies([{ name: "irpf_sessao", value: "vencida", url: page.url() }]);
    await page.goto(`/conversas/${ID_DEMO}`);
    await expect(page).toHaveURL(/\/login$/);
  });
});

test.describe("saudação", () => {
  const daSessao = ({ pathname }: URL) => pathname === "/api/v1/sessao";

  test("a da hora já vem no HTML, e o nome entra com a sessão sem mover nada", async ({ page }) => {
    const erros: string[] = [];
    page.on("pageerror", (erro) => erros.push(erro.message));
    await entrar(page);
    // O HTML leva a hora do servidor, que não é a do relógio fixo da página.
    const html = await (await page.request.get("/")).text();
    expect(html).toMatch(/<h1>(<span[^>]*>)+(Bom dia|Boa tarde|Boa noite)</);

    const sessao = await segurarRespostas(page, daSessao);
    await page.reload();
    await sessao.lida;
    const titulo = page.getByRole("heading", { level: 1 });
    await expect(titulo).toHaveText(/^Boa tarde\s*O que você quer verificar\?$/);
    const passou = await porOndePassa(page.getByText("O que você quer verificar?"));
    sessao.soltar();
    await expect(titulo).toHaveText(/^Boa tarde, Helena\.\s*O que você quer verificar\?$/);
    await expect(titulo.locator("svg")).toBeVisible();
    expect(await passou()).toHaveLength(1);
    expect(await violacoes(page)).toEqual([]);
    expect(erros).toEqual([]);
  });

  test.describe("no celular", () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    for (const largura of [390, 320]) {
      test(`com ${largura} px, o nome comprido chega sem mover o que a pessoa ia tocar`, async ({ page }) => {
        await page.setViewportSize({ width: largura, height: 844 });
        await entrar(page);
        const sessao = await segurarRespostas(page, daSessao, { nome: "Dra. Maria-Fernanda Prado" });
        await page.reload();
        await sessao.lida;
        await page.evaluate(() => document.fonts.ready.then(() => undefined));
        const campo = page.getByRole("textbox", { name: "Pergunta" });
        const exemplo = page.getByRole("button", { name: "Quais são os cinco dossiês mais complexos?" });
        const passou = [await porOndePassa(campo), await porOndePassa(exemplo)];
        const { x, y, width } = (await exemplo.boundingBox())!;

        sessao.soltar();
        const titulo = page.getByRole("heading", { level: 1 });
        await expect(titulo).toHaveText(/^Boa tarde, Dra\. Maria-Fernanda\./);
        // O que encolhe é só o texto: o símbolo continua inteiro e na proporção dele.
        await expect(titulo.locator("svg")).toBeInViewport({ ratio: 1 });
        const simbolo = (await titulo.locator("svg").boundingBox())!;
        expect(simbolo.width / simbolo.height).toBeCloseTo(21.2 / 14.5, 2);
        for (const lugares of passou) expect(await lugares()).toHaveLength(1);
        // Perto da borda de cima: qualquer desvio levaria o toque ao exemplo de antes.
        await page.touchscreen.tap(x + width / 2, y + 8);
        await expect(campo).toHaveValue("Quais são os cinco dossiês mais complexos?");
        // O fim da frase que não coube fica recolhido, e a tela não rola para o lado.
        const sobra = page.getByRole("main").evaluate((no) => no.scrollWidth - no.clientWidth);
        expect(await sobra).toBe(0);
      });
    }
  });
});

test.describe("conversas", () => {
  test.beforeEach(async ({ page }) => {
    await entrar(page);
  });

  test("a conversa já vem no HTML da página, antes de o JavaScript rodar", async ({ page }) => {
    // Mesmos cookies da sessão do navegador, sem executar script nenhum.
    const html = await (await page.request.get(`/conversas/${ID_DEMO}`)).text();
    expect(html).toContain("Tipos de ativo por contribuinte");
    expect(html).toContain("Quais tipos de ativo existem e quais contribuintes os usam?");
    expect(html).toContain("TI-CONTA-APLICACAO");
  });

  test("a conversa com link público ativo também vem inteira no HTML da página", async ({ page }) => {
    // O endereço do link depende do navegador: montá-lo no servidor derrubava a conversa inteira.
    const html = await (await page.request.get(`/conversas/${ID_COMPARTILHADA}`)).text();
    expect(html).toContain('aria-label="Resposta do assistente"');
    expect(html).toMatch(/<button[^>]*aria-haspopup="dialog"[^>]*>.*?Compartilhar<\/span>/);
  });

  test("a barra lateral agrupa por data e abre a conversa", async ({ page }) => {
    const lista = page.getByRole("navigation", { name: "Conversas" });
    await expect(lista.getByRole("heading")).toHaveText([
      "Hoje",
      "Ontem",
      "Últimos 7 dias",
      "Últimos 30 dias",
      "Anteriores",
    ]);
    expect(await violacoes(page)).toEqual([]);

    await lista.getByRole("link", { name: "Tipos de ativo por contribuinte" }).click();
    await expect(page).toHaveURL(new RegExp(`/conversas/${ID_DEMO}$`));
    await expect(
      page.getByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" }),
    ).toBeVisible();
    await expect(lista.getByRole("link", { name: "Tipos de ativo por contribuinte" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  test("cada citação leva à fonte no painel", async ({ page }) => {
    await abrirConversa(page, ID_DEMO);
    await expect(page.getByRole("table")).toBeVisible();
    await expect(fontes(page)).toBeHidden();

    await page.getByRole("button", { name: "Fonte 3: Tipo de item, Imóvel" }).first().click();
    await expect(fontes(page)).toBeVisible();
    const emFoco = fontes(page).locator('li[aria-current="true"]');
    await expect(emFoco).toHaveCount(1);
    await expect(emFoco.getByRole("heading", { name: "Imóvel" })).toBeVisible();
    await expect(emFoco).toBeInViewport();
    expect(await violacoes(page)).toEqual([]);

    await fontes(page).getByRole("button", { name: "Fechar fontes" }).click();
    await expect(fontes(page)).toBeHidden();
  });

  test("o texto citado na resposta aparece inteiro, com as linhas da fonte", async ({ page }) => {
    await page.getByRole("textbox", { name: "Pergunta" }).fill("Como informo o carnê-leão?");
    await page.keyboard.press("Enter");
    const resposta = page.getByRole("article", { name: "Resposta do assistente" });
    for (const { texto } of respostaDaOrientacao().afirmacoes) {
      const citado = resposta.getByText(texto.split("\n")[1]!);
      // O `innerText` é o texto como a tela o mostra: sem as linhas, ele viria emendado.
      await expect.poll(() => citado.innerText()).toContain(texto);
    }
    expect(await violacoes(page)).toEqual([]);
  });

  test("o texto legal longo abre recortado, e recolher não perde a fonte de vista", async ({ page }) => {
    // Numa janela baixa o texto inteiro não cabe no painel, como o de um dispositivo de 3 mil caracteres.
    await page.setViewportSize({ width: 1280, height: 520 });
    await abrirConversa(page, ID_BASE_LEGAL);
    await page.getByRole("button", { name: "Fonte 5: Dispositivo legal, Carnê-Leão" }).first().click();
    const fonte = fontes(page).locator('li[aria-current="true"]');
    const texto = fonte.getByText(/^Imposto pago no Carnê-Leão/);
    const linhas = () =>
      texto.evaluate((p) => Math.round(p.clientHeight / parseFloat(getComputedStyle(p).lineHeight)));
    expect(await linhas()).toBe(6);

    // A última também fica inteira: sem ela não sobraria lista abaixo, e a rolagem não teria para onde ir.
    await fontes(page).getByRole("button", { name: "Ver o texto inteiro" }).last().click();
    await fonte.getByRole("button", { name: "Ver o texto inteiro" }).click();
    expect(await linhas()).toBeGreaterThan(20);
    // As quebras de linha do texto da lei continuam lá.
    expect((await texto.innerText()).split("\n").length).toBeGreaterThan(5);

    await fonte.getByRole("button", { name: "Recolher o texto" }).click();
    expect(await linhas()).toBe(6);
    await expect(fonte.getByRole("heading", { name: "Carnê-Leão" })).toBeInViewport();
  });

  test("teclado: Ctrl+K busca pelo título, Esc fecha, Ctrl+Shift+O abre nova conversa", async ({ page }) => {
    await abrirConversa(page, ID_DEMO);
    const lista = page.getByRole("navigation", { name: "Conversas" });

    await page.keyboard.press("Control+k");
    const busca = page.getByRole("searchbox", { name: "Buscar conversas pelo título" });
    await expect(busca).toBeFocused();
    await busca.fill("imóvel");
    await expect(lista.getByRole("link")).toHaveText([
      "Documentos exigidos para imóvel",
      "Ganho de capital na alienação de imóvel",
    ]);

    await page.keyboard.press("Escape");
    await expect(busca).toBeHidden();
    // A lista volta inteira: reaparece o que a busca tinha escondido.
    await expect(lista.getByRole("link", { name: "Tipos de ativo por contribuinte" })).toBeVisible();

    await page.keyboard.press("Control+Shift+O");
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByRole("textbox", { name: "Pergunta" })).toBeFocused();
  });

  test("alargar a janela com o menu aberto fecha a gaveta e a tela segue utilizável", async ({ page }) => {
    await page.setViewportSize({ width: 800, height: 900 });
    await page.getByRole("button", { name: "Abrir menu" }).click();
    await expect(page.getByRole("dialog", { name: "Menu" })).toBeVisible();

    await page.setViewportSize({ width: 1330, height: 900 });
    await expect(page.getByRole("dialog")).toHaveCount(0);
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    await campo.click({ timeout: 5_000 });
    await expect(campo).toBeFocused();
    await expect(page.locator("body")).not.toHaveCSS("pointer-events", "none");

    // De volta à largura estreita, a gaveta não reabre sozinha.
    await page.setViewportSize({ width: 800, height: 900 });
    await expect(page.getByRole("button", { name: "Abrir menu" })).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

  test("a barra lateral recolhe e a escolha vale depois de recarregar", async ({ page }) => {
    const barra = page.getByRole("complementary", { name: "Barra lateral" });
    await expect(barra).toBeVisible();
    await page.getByRole("button", { name: "Recolher barra lateral" }).click();
    await expect(page.getByRole("button", { name: "Abrir barra lateral" })).toBeVisible();
    await expect(barra).toHaveAttribute("inert");

    await page.reload();
    await expect(page.getByRole("button", { name: "Abrir barra lateral" })).toBeVisible();
    await page.getByRole("button", { name: "Abrir barra lateral" }).click();
    await expect(page.getByRole("button", { name: "Recolher barra lateral" })).toBeVisible();
  });

  test("um exemplo preenche o campo da pergunta", async ({ page }) => {
    await page.getByRole("button", { name: "Que documentos são exigidos para um imóvel?" }).click();
    await expect(page.getByRole("textbox", { name: "Pergunta" })).toHaveValue(
      "Que documentos são exigidos para um imóvel?",
    );
    await expect(page.getByRole("button", { name: "Enviar pergunta" })).toBeEnabled();
  });

  test("conversa inexistente e abstenção têm tela própria", async ({ page }) => {
    await page.goto(`/conversas/${"0".repeat(32)}`);
    await expect(page.getByRole("heading", { name: "Conversa não encontrada" })).toBeVisible();

    await page
      .getByRole("navigation", { name: "Conversas" })
      .getByRole("link", { name: "Cálculo do imposto devido" })
      .click();
    await expect(page.getByText("Não sei responder com segurança")).toBeVisible();
    await expect(page.getByText(/Motivo: a pergunta está fora do que o assistente faz\./)).toBeVisible();
    expect(await violacoes(page)).toEqual([]);
  });
});

test.describe("celular", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("a página não rola nem estoura a largura; o menu é uma gaveta", async ({ page }) => {
    await entrar(page, USUARIO_MOCK);
    await abrirConversa(page, ID_DEMO);

    // Só a conversa rola: o documento tem exatamente o tamanho da tela.
    const medidas = await page.evaluate(() => ({
      largura: [document.documentElement.scrollWidth, window.innerWidth],
      altura: [document.documentElement.scrollHeight, window.innerHeight],
    }));
    expect(medidas.largura[0]).toBe(medidas.largura[1]);
    expect(medidas.altura[0]).toBe(medidas.altura[1]);
    expect(medidas.largura[1]).toBe(390);

    // Em coluna estreita a tabela vira lista de rótulo e valor: nenhuma coluna fica cortada.
    await expect(page.getByRole("table")).toBeHidden();
    const linhas = page.getByRole("list", { name: "Tipos de ativo e contribuintes que os usam" });
    await expect(linhas.getByRole("listitem")).toHaveCount(4);
    await expect(linhas.getByRole("listitem").first()).toContainText("TI-CONTA-APLICACAO");

    await expect(async () => {
      await page.getByRole("button", { name: "Abrir menu" }).click();
      await expect(page.getByRole("dialog", { name: "Menu" })).toBeVisible({ timeout: 1000 });
    }).toPass();
    const menu = page.getByRole("dialog", { name: "Menu" });
    await expect(menu.getByText(NOME_MOCK, { exact: true })).toBeInViewport();
    expect(await violacoes(page)).toEqual([]);

    // Fechar sem escolher nada devolve o foco ao botão que abriu, mesmo depois do atalho da busca.
    for (const atalho of [null, "Control+K"]) {
      if (atalho) await page.keyboard.press(atalho);
      await page.keyboard.press("Escape");
      await expect(menu).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Abrir menu" })).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(menu).toBeVisible();
    }

    await menu.getByRole("link", { name: "Cálculo do imposto devido" }).click();
    await expect(menu).toBeHidden();
    await expect(page.getByText("Não sei responder com segurança")).toBeVisible();
  });

  test("as fontes abrem como folha sobre a conversa", async ({ page }) => {
    await entrar(page);
    await abrirConversa(page, ID_DEMO);
    await expect(async () => {
      await page.getByRole("button", { name: "Fontes", exact: true }).click();
      await expect(page.getByRole("dialog", { name: /^Fontes/ })).toBeVisible({ timeout: 1000 });
    }).toPass();
    await expect(page.getByRole("dialog", { name: /^Fontes/ }).getByRole("listitem")).toHaveCount(9);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();
  });
});
