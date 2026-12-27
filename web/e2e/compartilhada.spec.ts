import { expect, test, type Page } from "@playwright/test";
import { TOKEN_COMPARTILHADO, TOKEN_HOSTIL } from "../mocks/dados.ts";
import { NOME_MOCK, USUARIO_MOCK } from "../mocks/handlers.ts";
import {
  blocosDeCada,
  // O grupo pendente no web (#272) fica fora do link hostil, no mock e aqui.
  CASOS_NO_WEB as CASOS,
  junto,
  leituras,
  lidoComNumeros,
  revelado,
  ROTULOS,
  type BlocoLido,
} from "../src/test/retrato-publico.ts";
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
  for (const daConta of [NOME_MOCK, USUARIO_MOCK]) await expect(page.getByText(daConta)).toHaveCount(0);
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
});

/** O que se confere em cada resposta do retrato hostil, lido no navegador. */
interface Visto {
  innerText: string;
  textContent: string;
  html: string;
  /** Os blocos, um depois do outro, com o número que o navegador escreve antes de cada item de lista numerada. */
  lido: string;
  listasNumeradas: number;
  /** Bloco a bloco (parágrafo, item, célula), pelo `textContent` e pelo `innerText`. */
  blocos: BlocoLido[];
}

/** O corpo de cada resposta: o markdown renderizado, sem o título da mensagem nem as fontes. */
const CORPO = 'article[aria-label="Resposta do assistente"] > h2 + div';

/**
 * O texto embutido em script como ele é: sem as sequências `\uXXXX` e sem as barras de escape,
 * quantas forem. É o que deixa procurar um texto dentro do que a página carrega para o navegador.
 */
const semEscape = (texto: string): string =>
  texto
    .replace(/\\+u([0-9a-f]{4})/gi, (_, codigo: string) => String.fromCharCode(parseInt(codigo, 16)))
    .replaceAll("\\", "");

for (const comJavaScript of [false, true]) {
  test.describe(`link público com dado que a API deixou passar, ${comJavaScript ? "com" : "sem"} JavaScript`, () => {
    test.use({ javaScriptEnabled: comJavaScript });

    test("CPF, CNPJ e número longo não chegam ao HTML nem ao que se lê", async ({ page, request }) => {
      const escondidos = [...new Set(CASOS.flatMap((caso) => caso.esconde))];
      expect(escondidos.length).toBeGreaterThan(8);

      // O HTML de produção, com o que vai embutido para o navegador: é o que um leitor sem
      // JavaScript, um robô ou a opção "ver código-fonte" recebem.
      const resposta = await request.get(`/c/${TOKEN_HOSTIL}`);
      expect(resposta.status()).toBe(200);
      const fonte = await resposta.text();
      for (const dado of escondidos) expect(junto(fonte), dado).not.toContain(dado);
      expect(fonte).not.toMatch(/cpf:/i);

      // O markdown da resposta fica no servidor: o que vai embutido para o navegador é só o
      // texto já conferido. A prova de que o embutido leva o texto da página é que o texto de um
      // bloco aparece nele também, além de no HTML.
      const embutido = semEscape(fonte);
      expect(embutido.split("Empresa [CNPJ] paga.").length - 1).toBeGreaterThanOrEqual(2);
      for (const caso of CASOS) {
        if (caso.esconde.length === 0) continue;
        expect(fonte, caso.id).not.toContain(caso.markdown);
        expect(embutido, caso.id).not.toContain(semEscape(JSON.stringify(caso.markdown).slice(1, -1)));
      }

      await page.goto(`/c/${TOKEN_HOSTIL}`);
      // A prova de que o navegador rodou, ou não, os scripts que a página traz.
      expect(fonte).toContain("__next_f");
      const rodou = await page.evaluate(() => "__next_f" in window);
      expect(rodou).toBe(comJavaScript);

      // Título, pergunta e fontes: texto que a página mostra como veio.
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Titular [CPF]");
      await expect(page).toHaveTitle(/Titular \[CPF\]/);
      await expect(page.getByText("Pergunta sobre o titular [CPF]")).toHaveCount(1);
      await expect(page.getByText("Informe de [CPF]")).toHaveCount(1);

      // A página inteira, como o navegador a lê: innerText (o que está na tela), textContent
      // (tudo o que está no HTML) e o texto com os números de lista.
      const corpo = page.locator("body");
      const pagina = [
        await corpo.evaluate((no) => (no as HTMLElement).innerText),
        (await corpo.textContent()) ?? "",
        await corpo.evaluate(lidoComNumeros),
      ];
      for (const lida of pagina) {
        for (const dado of escondidos) expect(junto(lida), dado).not.toContain(dado);
        expect(lida).not.toMatch(/cpf:/i);
      }

      // O HTML inicial do servidor, sem passar por script nenhum: o texto EXATO de cada bloco de
      // cada resposta. É o que pega o pedaço de número que sobra ao lado do rótulo.
      const inicial = await page.evaluateHandle(
        ([html, seletor]) => [
          ...new DOMParser().parseFromString(html, "text/html").querySelectorAll(seletor),
        ],
        [fonte, CORPO] as const,
      );
      const doServidor = await inicial.evaluate(blocosDeCada);
      expect(doServidor).toHaveLength(CASOS.length);
      CASOS.forEach((caso, n) => {
        expect(
          doServidor[n]?.map((bloco) => bloco.texto),
          caso.id,
        ).toEqual(caso.blocos);
      });

      // Uma resposta para cada caso, na ordem do arquivo.
      const respostas = page.getByRole("article", { name: "Resposta do assistente" });
      await expect(respostas).toHaveCount(CASOS.length);
      const blocos = await page.locator(CORPO).evaluateAll(blocosDeCada);
      const vistos: Visto[] = (
        await respostas.evaluateAll((artigos) =>
          artigos.map((no) => ({
            innerText: (no as HTMLElement).innerText,
            textContent: no.textContent ?? "",
            html: no.outerHTML,
            listasNumeradas: no.querySelectorAll("ol").length,
          })),
        )
      ).map((visto, n) => ({
        ...visto,
        blocos: blocos[n] ?? [],
        lido: (blocos[n] ?? []).map((bloco) => bloco.texto).join(" "),
      }));
      CASOS.forEach((caso, n) => {
        const visto = vistos[n];
        if (visto === undefined) throw new Error(`sem a resposta do caso ${caso.id}`);
        // O bloco inteiro, no navegador: pelo `textContent` e pelo que está na tela (`innerText`).
        expect(
          visto.blocos.map((bloco) => bloco.texto),
          caso.id,
        ).toEqual(caso.blocos);
        for (const bloco of visto.blocos) {
          if (bloco.naTela !== null) expect(bloco.naTela, caso.id).toBe(bloco.texto);
        }
        for (const onde of [
          visto.innerText,
          visto.textContent,
          visto.lido,
          visto.html,
          ...leituras(visto.html),
        ]) {
          for (const dado of caso.esconde) expect(junto(onde), caso.id).not.toContain(dado);
        }
        for (const bloco of visto.blocos) expect(revelado(bloco.texto), caso.id).toBeNull();
        for (const trecho of caso.mostra) expect(visto.innerText, caso.id).toContain(trecho);
        const rotulos = ROTULOS.filter((rotulo) => visto.innerText.includes(rotulo));
        if (caso.grupo === "fica") expect(rotulos, caso.id).toEqual([]);
        else if (caso.grupo !== "atributo") expect(rotulos, caso.id).not.toEqual([]);
        if (caso.grupo === "lista") expect(visto.listasNumeradas, caso.id).toBe(0);
      });

      // Os casos da reprodução: os grupos do CPF separados por espaços seguidos, em célula.
      const celulas = respostas.nth(
        CASOS.findIndex((caso) => caso.id === "cpf_em_celula_com_espacos_seguidos"),
      );
      await expect(celulas.getByRole("cell")).toHaveText(["CT-001", "[CPF]", "CT-002", "[CPF]"]);
      expect(await celulas.getByRole("table").evaluate((no) => (no as HTMLElement).innerText)).not.toMatch(
        /[0-9]{3}\s+[0-9]{3}/,
      );

      // As reproduções da rodada 3: o número partido por negrito, conferido na célula inteira.
      for (const [id, celulas] of [
        ["cnpj_com_o_primeiro_grupo_em_negrito_em_celula", ["Fonte", "CNPJ", "CT-001", "[CNPJ]"]],
        [
          "cpf_com_a_raiz_em_negrito_seguido_de_tres_anos_em_celula",
          ["Dossiê", "Titular e exercícios", "CT-001", "[número]"],
        ],
      ] as const) {
        const tabela = respostas.nth(CASOS.findIndex((caso) => caso.id === id)).getByRole("table");
        await expect(tabela.locator("th, td")).toHaveText([...celulas]);
        await expect(tabela.locator("th, td")).toHaveText([...celulas], { useInnerText: true });
        // O HTML da tabela sem as marcas: só as células, e nada entre elas.
        expect(
          await tabela.evaluate((no) => no.outerHTML.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|")),
        ).toBe(`|${celulas.join("|")}|`);
      }
      for (const id of [
        "cnpj_com_o_primeiro_grupo_em_negrito",
        "cpf_com_a_raiz_em_negrito_seguido_de_tres_anos",
      ]) {
        const paragrafo = respostas.nth(CASOS.findIndex((caso) => caso.id === id)).locator("p");
        expect(await paragrafo.evaluate((no) => no.innerHTML), id).not.toMatch(/[0-9<]/);
      }

      if (comJavaScript) expect(await violacoes(page)).toEqual([]);
    });
  });
}
