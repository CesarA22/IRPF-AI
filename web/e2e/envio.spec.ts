import { expect, test, type Page } from "@playwright/test";
import { entrar, ouvirAnuncios, violacoes } from "./apoio.ts";

// As perguntas daqui criam conversas no mock, que é o mesmo para todos os testes. Por isso nenhuma
// fala de "imóvel" nem de "tipos de ativo": são os títulos que os testes da lista procuram.
const PRIMEIRA = "Quais são os cinco dossiês mais complexos?";
const SEGUNDA = "E quais itens estão sem documento?";
const TERCEIRA = "Quais dossiês têm bens no exterior?";
const QUARTA = "E em quantas jurisdições?";
const RASCUNHO = "E quais deles têm conta em corretora?";
const QUINTA = "Quais dossiês têm dependentes?";
const SEXTA = "E quais têm pensão alimentícia?";
const SETIMA = "Quais dossiês receberam herança?";
const OITAVA = "E quais têm inventário aberto?";
const NONA = "Quais dossiês têm consórcio em andamento?";
const DECIMA = "Quais dossiês têm veículo financiado?";
const FORA_DO_AR = "Quais dossiês têm pendência? #llm_indisponivel";

/**
 * Segura o `POST /v1/chat` no navegador até o teste soltar: parar deixa de depender de quanto o
 * mock demora. Devolve a função que solta e deixa os pedidos seguintes passarem.
 */
async function segurarOChat(page: Page): Promise<() => Promise<void>> {
  let abrir = (): void => undefined;
  const porta = new Promise<void>((resolver) => (abrir = resolver));
  await page.route("**/api/v1/chat", async (rota) => {
    await porta;
    // O pedido que a tela cancelou enquanto esperava não tem mais para onde seguir.
    await rota.continue().catch(() => undefined);
  });
  return async () => {
    abrir();
    await page.unroute("**/api/v1/chat");
  };
}

/**
 * Envia a primeira pergunta e segura no navegador a ida para a conversa que ela cria, para a pessoa
 * escolher outro lugar no meio dela. Devolve o link da conversa na lista e a função que solta a ida.
 */
async function enviarESegurarAIda(page: Page, pergunta: string) {
  let caminho = "";
  let soltar = (): void => undefined;
  const porta = new Promise<void>((resolver) => (soltar = resolver));
  await page.route(
    (url) => url.pathname === caminho,
    async (rota) => {
      await porta;
      // A navegação que a pessoa trocou por outra não tem mais para onde seguir.
      await rota.continue().catch(() => undefined);
    },
  );
  // O id da conversa nasce no navegador e vai com a pergunta.
  const enviada = page
    .waitForRequest((pedido) => pedido.method() === "POST" && pedido.url().endsWith("/api/v1/chat"))
    .then((pedido) => {
      caminho = `/conversas/${(pedido.postDataJSON() as { conversation_id: string }).conversation_id}`;
    });
  const campo = page.getByRole("textbox", { name: "Pergunta" });
  await campo.fill(pergunta);
  await campo.press("Enter");
  await enviada;
  const naLista = page.getByRole("navigation", { name: "Conversas" }).locator(`a[href="${caminho}"]`);
  await expect(naLista).toBeVisible();
  return { naLista, soltar };
}

test.describe("envio da pergunta", () => {
  test.beforeEach(async ({ page }) => {
    await entrar(page);
  });

  test("Enter abre a conversa, mostra o andamento e traz a resposta; o botão envia a seguinte", async ({
    page,
  }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    const andamento = page.getByRole("status", { name: "Andamento da resposta" });
    const conversa = page.getByRole("main");
    const respostas = conversa.getByRole("article", { name: "Resposta do assistente" });

    const ouvidos = await ouvirAnuncios(page);
    // O chat fica preso enquanto o teste olha o andamento: sem isso, em máquina carregada a
    // resposta chega antes da conferência.
    let soltar = await segurarOChat(page);
    await campo.fill(PRIMEIRA);
    await campo.press("Enter");
    await expect(andamento).toHaveText("Enviando a pergunta");
    await soltar();

    // A conversa nasce com endereço próprio, com a pergunta nela.
    await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
    await expect(conversa.getByText(PRIMEIRA)).toBeVisible();
    // Quem estava escrevendo continua com o foco no campo.
    await expect(campo).toBeFocused();
    await expect(campo).toHaveValue("");

    await expect(respostas).toHaveCount(1);
    await expect(andamento).toBeEmpty();
    // A conversa nova entra na barra lateral, marcada como a atual.
    const lista = page.getByRole("navigation", { name: "Conversas" });
    await expect(lista.locator('a[aria-current="page"]')).toHaveAttribute(
      "href",
      new URL(page.url()).pathname,
    );
    expect(await violacoes(page)).toEqual([]);

    soltar = await segurarOChat(page);
    await campo.fill(SEGUNDA);
    const enviar = page.getByRole("button", { name: "Enviar pergunta" });
    // Clique duplo: o segundo clique cai no botão já como parar, e não interrompe o que saiu.
    await enviar.dblclick();
    await expect(conversa.getByText(SEGUNDA)).toBeVisible();
    // Enquanto a resposta não chega, o botão é o de parar, e a conversa mostra o andamento.
    await expect(page.getByRole("button", { name: "Parar resposta" })).toBeVisible();
    await expect(andamento).toHaveText("Enviando a pergunta");
    await expect(respostas).toHaveCount(1);
    await soltar();
    await expect(respostas).toHaveCount(2);
    await expect(andamento).toBeEmpty();
    expect(await ouvidos()).toEqual(["Resposta recebida.", "Resposta recebida."]);
    // O botão volta a ser o de enviar, desabilitado, e o foco de quem clicou nele vai para o campo.
    await expect(enviar).toBeDisabled();
    await expect(campo).toBeFocused();

    // Recarregar mostra o que a API guardou: as duas perguntas e as duas respostas.
    await page.reload();
    await expect(conversa.getByText(PRIMEIRA)).toBeVisible();
    await expect(conversa.getByText(SEGUNDA)).toBeVisible();
    await expect(respostas).toHaveCount(2);
    // Nada chegou agora: a região continua vazia.
    await ouvirAnuncios(page);
  });

  test("parar interrompe o envio e a resposta, e tentar de novo responde no mesmo lugar", async ({
    page,
  }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    const conversa = page.getByRole("main");
    const respostas = conversa.getByRole("article", { name: "Resposta do assistente" });
    const parar = page.getByRole("button", { name: "Parar resposta" });
    const enviar = page.getByRole("button", { name: "Enviar pergunta" });
    const tentar = conversa.getByRole("button", { name: "Tentar de novo" });
    const INTERROMPIDO = "O envio foi interrompido. A pergunta continua aqui.";
    const interrompido = conversa.getByText(INTERROMPIDO);
    const ouvidos = await ouvirAnuncios(page);
    // Quatro interrupções, duas respostas inteiras e duas varreduras de acessibilidade no mesmo fluxo.
    test.slow();
    // Cada pergunta que sai do navegador, inclusive a que é cancelada antes de chegar ao mock.
    let envios = 0;
    page.on("request", (pedido) => {
      if (pedido.method() === "POST" && new URL(pedido.url()).pathname === "/api/v1/chat") envios += 1;
    });

    // Na tela inicial: Esc interrompe o primeiro envio, e a pergunta continua no campo.
    let soltar = await segurarOChat(page);
    await campo.fill(TERCEIRA);
    await campo.press("Enter");
    await expect(parar).toBeVisible();
    await campo.press("Escape");
    await expect(interrompido).toBeVisible();
    await expect(campo).toHaveValue(TERCEIRA);
    await expect(page).toHaveURL(/\/$/);
    expect(await violacoes(page)).toEqual([]);

    // O clique em parar, com o texto ainda no campo, interrompe e não envia de novo: o botão
    // volta a ser o de enviar dentro do próprio clique, e o formulário não pode ser submetido.
    await enviar.click();
    await expect(parar).toBeVisible();
    // O clique só vem com o pedido já na rede: a conta dos envios depende disso.
    await expect.poll(() => envios).toBe(2);
    await parar.click();
    await expect(interrompido).toBeVisible();
    await expect(enviar).toBeEnabled();
    expect(envios).toBe(2);

    // Enter preso com o foco no botão: a repetição do teclado não alterna entre parar e enviar.
    await enviar.click();
    await expect(parar).toBeVisible();
    await expect.poll(() => envios).toBe(3);
    await parar.focus();
    for (let vez = 0; vez < 4; vez += 1) await page.keyboard.down("Enter");
    await page.keyboard.up("Enter");
    await expect(interrompido).toBeVisible();
    await expect(enviar).toBeEnabled();
    expect(envios).toBe(3);
    await soltar();

    await enviar.click();
    await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
    await expect(respostas).toHaveCount(1);
    // Quem enviou pelo botão também chega à conversa com o foco no campo.
    await expect(campo).toBeFocused();
    expect(envios).toBe(4);

    // Na conversa: o botão interrompe, a pergunta fica com o aviso e com a nova tentativa. O
    // rascunho da pergunta seguinte, escrito durante a espera, continua no campo e não é enviado.
    soltar = await segurarOChat(page);
    await campo.fill(QUARTA);
    await campo.press("Enter");
    await expect(parar).toBeVisible();
    await expect.poll(() => envios).toBe(5);
    await campo.fill(RASCUNHO);
    // Clique duplo: o primeiro para, e o segundo cai no botão já como enviar, com texto no campo.
    await parar.dblclick();
    await expect(conversa.getByText("Você interrompeu esta resposta.")).toBeVisible();
    await expect(page.getByRole("status", { name: "Andamento da resposta" })).toBeEmpty();
    await expect(campo).toHaveValue(RASCUNHO);
    await expect(respostas).toHaveCount(1);
    expect(envios).toBe(5);
    expect(await violacoes(page)).toEqual([]);
    await soltar();

    await tentar.click();
    // O botão some com a nova tentativa: o foco vai para o campo, de onde Esc interrompe.
    await expect(campo).toBeFocused();
    await expect(respostas).toHaveCount(2);
    await expect(tentar).toHaveCount(0);
    await expect(conversa.getByText(QUARTA)).toHaveCount(1);
    // Só a nova tentativa saiu: o rascunho segue no campo, à espera de quem o escreveu.
    await expect(campo).toHaveValue(RASCUNHO);
    expect(envios).toBe(6);
    // Cada desfecho foi anunciado uma vez, na mesma região, da tela inicial à conversa.
    expect(await ouvidos()).toEqual([
      INTERROMPIDO,
      INTERROMPIDO,
      INTERROMPIDO,
      "Resposta recebida.",
      "Você interrompeu esta resposta.",
      "Resposta recebida.",
    ]);
  });

  // A API de verdade costuma responder em menos de um segundo. Aqui a resposta inteira chega junto com
  // os cabeçalhos: quando a página da conversa monta, o turno já terminou.
  const responderDeUmaVez = (page: Page) =>
    page.route("**/api/v1/chat", async (rota) => {
      const inteira = await rota.fetch();
      await rota.fulfill({ response: inteira });
    });

  test("resposta que termina antes de a conversa montar: é anunciada, e o foco continua no campo", async ({
    page,
  }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    const conversa = page.getByRole("main");
    const respostas = conversa.getByRole("article", { name: "Resposta do assistente" });
    await responderDeUmaVez(page);
    const ouvidos = await ouvirAnuncios(page);

    await campo.fill(QUINTA);
    await campo.press("Enter");
    await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
    await expect(respostas).toHaveCount(1);
    await expect(campo).toBeFocused();
    expect(await ouvidos()).toEqual(["Resposta recebida."]);

    // A pergunta seguinte, da própria conversa, também devolve o foco a quem escreve.
    await campo.fill(SEXTA);
    await campo.press("Enter");
    await expect(respostas).toHaveCount(2);
    await expect(campo).toBeFocused();
    expect(await ouvidos()).toEqual(["Resposta recebida.", "Resposta recebida."]);
  });

  test("quem vai para outra conversa no meio da ida não ouve o desfecho antigo ao abrir a primeira pela lista", async ({
    page,
  }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    const conversa = page.getByRole("main");
    const outra = page.getByRole("link", { name: "Cálculo do imposto devido" });
    await responderDeUmaVez(page);
    const ouvidos = await ouvirAnuncios(page);
    const { naLista, soltar } = await enviarESegurarAIda(page, SETIMA);
    await outra.click();
    soltar();
    await expect(page.getByRole("heading", { level: 1, name: "Cálculo do imposto devido" })).toBeVisible();

    await naLista.click();
    await expect(conversa.getByText(SETIMA)).toBeVisible();
    await expect(naLista).toBeFocused();
    // O primeiro anúncio é o da pergunta seguinte: ao abrir a conversa, não houve nenhum.
    await campo.fill(OITAVA);
    await campo.press("Enter");
    await expect(conversa.getByRole("article", { name: "Resposta do assistente" })).toHaveCount(2);
    await expect.poll(ouvidos).toEqual(["Resposta recebida."]);
  });

  test("quem pede 'Nova conversa' no meio da ida recomeça em branco, e a pergunta fica na conversa dela", async ({
    page,
  }) => {
    const campo = page.getByRole("textbox", { name: "Pergunta" });
    const conversa = page.getByRole("main");
    const { naLista, soltar } = await enviarESegurarAIda(page, NONA);
    await page.getByRole("link", { name: "Nova conversa Ctrl Shift O" }).click();
    await expect(campo).toHaveValue("");
    await expect(campo).toBeFocused();
    soltar();

    // A pergunta seguinte abre outra conversa, e a primeira está inteira na dela.
    await campo.fill(DECIMA);
    await campo.press("Enter");
    await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
    await expect(conversa.getByText(DECIMA)).toBeVisible();
    await naLista.click();
    await expect(conversa.getByText(NONA)).toBeVisible();
    await expect(conversa.getByText(DECIMA)).toHaveCount(0);
    await expect(conversa.getByRole("article", { name: "Resposta do assistente" })).toHaveCount(1);
  });

  for (const [quando, preparar] of [
    ["depois de a conversa montar", async () => undefined],
    ["antes de a conversa montar", responderDeUmaVez],
  ] as const) {
    test(`serviço de IA fora do ar, falha ${quando}: a pergunta fica com o motivo, e ele é anunciado`, async ({
      page,
    }) => {
      const campo = page.getByRole("textbox", { name: "Pergunta" });
      const conversa = page.getByRole("main");
      await preparar(page);
      const ouvidos = await ouvirAnuncios(page);
      await campo.fill(FORA_DO_AR);
      await campo.press("Enter");

      await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
      const motivo = conversa.getByText(/O serviço de IA está indisponível no momento\./);
      await expect(motivo).toBeVisible();
      await expect(conversa.getByRole("article")).toHaveCount(0);
      await expect(page.getByRole("status", { name: "Andamento da resposta" })).toBeEmpty();
      expect(await ouvidos()).toEqual([await motivo.textContent()]);

      // Quem volta à conversa encontra o motivo nela, e não o ouve de novo.
      await page.reload();
      await expect(motivo).toBeVisible();
      await ouvirAnuncios(page);
    });
  }
});

test.describe("campo da pergunta", () => {
  // No computador o campo fica em uma coluna; no toque, em uma linha com o botão. A altura é do
  // navegador, e só aqui dá para conferir: o jsdom não calcula layout.
  for (const [nome, opcoes] of [
    ["no computador", {}],
    ["no toque", { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }],
  ] as const) {
    test.describe(nome, () => {
      test.use(opcoes);

      test("cresce com o texto até o teto, rola depois dele e volta a uma linha", async ({ page }) => {
        await entrar(page);
        const campo = page.getByRole("textbox", { name: "Pergunta" });
        const medidas = () =>
          campo.evaluate((el: HTMLTextAreaElement) => ({
            altura: el.offsetHeight,
            escondido: el.scrollHeight - el.clientHeight,
          }));
        const vazio = await medidas();

        await campo.fill("uma linha\nduas\ntrês\nquatro");
        await expect.poll(async () => (await medidas()).altura).toBeGreaterThan(vazio.altura * 2);
        expect((await medidas()).escondido).toBe(0);

        await campo.fill("linha\n".repeat(40));
        await expect.poll(async () => (await medidas()).altura).toBe(200);
        expect((await medidas()).escondido).toBeGreaterThan(0);

        await campo.fill("");
        await expect.poll(medidas).toEqual(vazio);
      });

      test("acima do limite, diz o motivo sob o campo e não envia; no limite, a API aceita", async ({
        page,
      }) => {
        await entrar(page);
        const campo = page.getByRole("textbox", { name: "Pergunta" });
        const enviar = page.getByRole("button", { name: "Enviar pergunta" });
        const largura = (await campo.boundingBox())!.width;

        await campo.fill("a".repeat(2_431));
        await expect(campo).toHaveAccessibleDescription("A pergunta passou do limite de 2.000 caracteres.");
        await expect(page.getByText("Ela tem 2.431.")).toBeVisible();
        await expect(enviar).toBeDisabled();
        expect((await campo.boundingBox())!.width).toBe(largura);
        expect(await violacoes(page)).toEqual([]);

        // O que o campo deixa passar a API aceita: a tela só vai à conversa depois de ela confirmar.
        await campo.fill("a".repeat(2_000));
        await expect(page.getByRole("alert").filter({ hasText: "limite" })).toHaveCount(0);
        await enviar.click();
        await expect(page).toHaveURL(/\/conversas\/[0-9a-f]{32}$/);
      });
    });
  }
});
