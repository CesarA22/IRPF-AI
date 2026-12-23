import { expect, test, type Page } from "@playwright/test";
import { CPF_DE_TESTE, PSEUDONIMO_DE_TESTE, TOKEN_COMPARTILHADO, TOKEN_HOSTIL } from "../mocks/dados.ts";
import { USUARIO_MOCK } from "../mocks/handlers.ts";
import { conferirCabecalhos, entrar, violacoes } from "./apoio.ts";

const LINK = `/c/${TOKEN_COMPARTILHADO}`;
/** Token no formato certo que não é de link nenhum: para a API, igual a um link revogado. */
const DESCONHECIDO = `/c/${TOKEN_COMPARTILHADO.replace("001", "002")}`;
const FORA_DO_FORMATO = "/c/token-de-exemplo";
const TITULO = "Ranking de complexidade dos dossiês";
const TABELA_LARGA = "Dossiês mais complexos por score ponderado (top 4)";

/** O que a página pede à API pelo navegador, e o que o navegador reclama no console. */
function vigiar(page: Page) {
  const pedidos: string[] = [];
  const reclamacoes: string[] = [];
  page.on("request", (pedido) => {
    if (new URL(pedido.url()).pathname.startsWith("/api/")) pedidos.push(pedido.url());
  });
  page.on("console", (mensagem) => {
    if (mensagem.type() === "error" || /Content Security Policy/i.test(mensagem.text())) {
      reclamacoes.push(mensagem.text());
    }
  });
  page.on("pageerror", (falha) => reclamacoes.push(String(falha)));
  return { pedidos, reclamacoes };
}

async function conferirSoLeitura(page: Page) {
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await expect(page.getByRole("button")).toHaveCount(0);
  await expect(page.getByRole("navigation")).toHaveCount(0);
  await expect(page.getByRole("link")).toHaveCount(0);
  await expect(page.locator("form, input, textarea")).toHaveCount(0);
  await expect(page.getByText(USUARIO_MOCK)).toHaveCount(0);
  await expect(page.getByText("Sair")).toHaveCount(0);
}

test.describe("link público", () => {
  test("sem sessão: a conversa abre pronta, só para leitura, sem pedir nada à API pelo navegador", async ({
    page,
  }) => {
    const { pedidos, reclamacoes } = vigiar(page);
    const resposta = await page.goto(LINK);

    expect(resposta?.status()).toBe(200);
    expect(new URL(page.url()).pathname).toBe(LINK);
    const cabecalhos = resposta?.headers() ?? {};
    conferirCabecalhos(cabecalhos, { origem: "no-referrer" });
    expect(cabecalhos["cache-control"]).toContain("no-store");
    await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", /noindex/);
    await expect(page).toHaveTitle(`${TITULO} · IRPF AI`);

    await expect(page.getByRole("heading", { level: 1, name: TITULO })).toBeVisible();
    await expect(page.getByText("Somente leitura")).toBeVisible();
    await expect(page.getByText("Conversa compartilhada em 21 de dezembro de 2026")).toBeVisible();
    // A pergunta é a versão resumida da API, nunca o texto digitado.
    await expect(page.getByText("Pergunta sobre dossiês, mais, complexos")).toBeVisible();
    await expect(page.getByText("Quais são os dossiês mais complexos?")).toHaveCount(0);

    const respostas = page.getByRole("article", { name: "Resposta do assistente" });
    await expect(respostas).toHaveCount(2);
    const tabela = page.getByRole("region", { name: TABELA_LARGA });
    await expect(tabela.getByRole("row")).toHaveCount(5);
    // O nome do titular chega mascarado pela API, e é assim que aparece.
    await expect(tabela.getByRole("cell", { name: "[nome] [nome] (sintético)" }).first()).toBeVisible();
    await expect(page.getByText(/Duarte|Barros|Almeida|Castro/)).toHaveCount(0);
    await expect(page.getByText(/\d{3}\.\d{3}\.\d{3}-\d{2}|<cpf:/)).toHaveCount(0);
    // Proposto continua sinalizado na cópia pública.
    await expect(
      page.getByRole("region", { name: "Tipos de ativo e contribuintes que os usam" }).getByText("proposto"),
    ).toBeVisible();

    await conferirSoLeitura(page);

    // As fontes de cada resposta: recolhidas, e abertas por quem quiser ver.
    const fontes = respostas.first().locator("details");
    await expect(fontes.getByRole("group", { name: "Dossiê" })).toBeHidden();
    await fontes.locator("summary").click();
    await expect(fontes.getByRole("group", { name: "Dossiê" })).toContainText("CT-004");
    await expect(fontes.getByRole("group", { name: "Consulta ao grafo" })).toContainText("1 consulta");

    expect(await violacoes(page)).toEqual([]);
    expect(pedidos).toEqual([]);
    expect(reclamacoes).toEqual([]);
  });

  test("sem JavaScript: a conversa, a tabela e as fontes continuam lá", async ({ browser }) => {
    const contexto = await browser.newContext({ javaScriptEnabled: false });
    const page = await contexto.newPage();
    await page.goto(LINK);
    await expect(page.getByRole("heading", { level: 1, name: TITULO })).toBeVisible();
    await expect(page.getByRole("region", { name: TABELA_LARGA }).getByRole("row")).toHaveCount(5);
    const fontes = page.getByRole("article").first().locator("details");
    await fontes.locator("summary").click();
    await expect(fontes.getByRole("group", { name: "Dossiê" })).toContainText("CT-004");
    await contexto.close();
  });

  test("com sessão: a mesma página pública, sem nada da conta de quem abre", async ({ page, browser }) => {
    await entrar(page);
    const { pedidos } = vigiar(page);
    await page.goto(LINK);
    await expect(page.getByRole("heading", { level: 1, name: TITULO })).toBeVisible();
    await conferirSoLeitura(page);
    // Quem tem sessão vê a pergunta resumida e o nome mascarado, como qualquer outra pessoa.
    await expect(page.getByText("Pergunta sobre dossiês, mais, complexos")).toBeVisible();
    await expect(page.getByText(/Duarte|Barros|Almeida|Castro/)).toHaveCount(0);
    expect(pedidos).toEqual([]);

    const anonimo = await (await browser.newContext()).newPage();
    await anonimo.goto(LINK);
    expect(await page.locator("main").innerText()).toBe(await anonimo.locator("main").innerText());
    await anonimo.context().close();
  });

  test("link que não existe ou fora do formato: a mesma página neutra, com 404", async ({
    page,
    request,
  }) => {
    const vistas: string[] = [];
    for (const caminho of [DESCONHECIDO, FORA_DO_FORMATO]) {
      const resposta = await page.goto(caminho);
      expect(resposta?.status()).toBe(404);
      const cabecalhos = resposta?.headers() ?? {};
      conferirCabecalhos(cabecalhos, { origem: "no-referrer" });
      expect(cabecalhos["cache-control"]).toContain("no-store");
      expect(new URL(page.url()).pathname).toBe(caminho);

      await expect(page.getByRole("heading", { level: 1, name: "Link não encontrado" })).toBeVisible();
      await expect(page.getByText("Este link não existe ou não está mais disponível.")).toBeVisible();
      await expect(page.locator('meta[name="robots"]').first()).toHaveAttribute("content", /noindex/);
      await conferirSoLeitura(page);
      expect(await violacoes(page)).toEqual([]);
      vistas.push(`${await page.title()}\n${await page.locator("body").innerText()}`);
    }
    // Nada na página distingue um caso do outro, nem repete o token.
    expect(vistas[0]).toBe(vistas[1]);
    expect(vistas[0]).not.toMatch(/revogad|exclu[ií]d|expir|inválid|token/i);

    // Com sessão, o mesmo 404: a página não muda para quem está dentro.
    await entrar(page);
    expect((await page.request.get(DESCONHECIDO)).status()).toBe(404);
    // E sem navegador nenhum (um robô, um curl): 404, e não o redirecionamento ao login.
    expect((await request.get(DESCONHECIDO, { maxRedirects: 0 })).status()).toBe(404);
  });

  test("celular: a página cabe na largura, e a tabela larga rola dentro dela", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(LINK);
    await expect(page.getByRole("heading", { level: 1, name: TITULO })).toBeVisible();
    const sobra = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(sobra).toBe(0);

    const tabela = page.getByRole("region", { name: TABELA_LARGA });
    const medidas = await tabela.evaluate((el) => ({ conteudo: el.scrollWidth, janela: el.clientWidth }));
    expect(medidas.conteudo).toBeGreaterThan(medidas.janela);
    // Rola pelo teclado: a região recebe foco.
    await tabela.focus();
    await expect(tabela).toBeFocused();
    await page.keyboard.press("ArrowRight");
    await expect.poll(() => tabela.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
    expect(await violacoes(page)).toEqual([]);
  });

  test("CPF e pseudônimo que só aparecem depois do markdown: não chegam ao HTML nem à tela", async ({
    page,
    request,
  }) => {
    const digitos = CPF_DE_TESTE.replace(/\D/g, "");
    const pseudonimo = PSEUDONIMO_DE_TESTE.slice(1, -1);
    /** Só letras, algarismos e dois-pontos: como o olho junta o que o HTML separa. */
    const junto = (texto: string) => texto.normalize("NFKC").replace(/[^0-9a-z:]/gi, "");

    // O HTML que o servidor manda, com o que vai embutido para o navegador: é o que um leitor
    // sem JavaScript, um robô ou a opção "ver código-fonte" recebem.
    const resposta = await request.get(`/c/${TOKEN_HOSTIL}`);
    expect(resposta.status()).toBe(200);
    const html = await resposta.text();
    expect(junto(html)).not.toContain(digitos);
    expect(junto(html)).not.toContain(pseudonimo);
    expect(html).not.toMatch(/cpf:/i);

    await page.goto(`/c/${TOKEN_HOSTIL}`);
    const resposta1 = page.getByRole("article", { name: "Resposta do assistente" });
    await expect(resposta1.getByRole("listitem")).toHaveText([
      "Titular com a pontuação escapada: [CPF].",
      "Titular com entidades: [CPF].",
      "Titular com negrito no meio: [CPF].",
      "Titular com o pseudônimo: [CPF].",
    ]);
    const tabela = page.getByRole("region", { name: "Titulares do dossiê" });
    await expect(tabela.getByRole("cell")).toHaveText(["CT-001", "[CPF]", "CT-002", "[CPF]"]);
    const lido = (await page.locator("body").textContent()) ?? "";
    expect(junto(lido)).not.toContain(digitos);
    expect(lido).not.toMatch(/cpf:/i);
    expect(await violacoes(page)).toEqual([]);
  });
});
