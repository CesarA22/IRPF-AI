import { randomUUID } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Browser, type Locator, type Page } from "@playwright/test";
import { SENHA_MOCK, USUARIO_MOCK } from "../mocks/handlers.ts";
import { AGORA } from "../playwright.config.ts";

/**
 * Fixa a data do navegador no mesmo instante do mock, para os grupos de data não mudarem. `passados`:
 * quantos milésimos depois dele, também na página que já está aberta.
 *
 * Só a data. `page.clock` troca também o `performance.now()`, que passa a andar à frente da linha do
 * tempo das animações, e cada uma delas começa até dois segundos atrasada, com o elemento invisível.
 */
export async function fixarRelogio(page: Page, passados = 0): Promise<void> {
  const fixar = (agora: number) => {
    globalThis.Date = new Proxy(Date, {
      construct: (data, partes) => Reflect.construct(data, partes.length > 0 ? partes : [agora]),
      get: (data, nome) => (nome === "now" ? () => agora : Reflect.get(data, nome)),
    });
  };
  const agora = Date.parse(AGORA) + passados;
  await page.addInitScript(fixar, agora);
  await page.evaluate(fixar, agora);
}

/**
 * Segura no navegador o que a API já respondeu aos pedidos que casam com `qual`. `lida` é o texto da
 * primeira resposta. `soltar` entrega todas, e dali em diante os pedidos seguem direto: um que ainda
 * passasse por aqui no fim do teste derrubaria a execução inteira. `campos`: os que a resposta, em JSON,
 * leva trocados.
 */
export async function segurarRespostas(page: Page, qual: (url: URL) => boolean, campos?: object) {
  const lida = Promise.withResolvers<string>();
  const solto = Promise.withResolvers<void>();
  let segurando = true;
  await page.route(qual, async (rota) => {
    if (!segurando || rota.request().headers()["next-router-prefetch"]) return rota.continue();
    const resposta = await rota.fetch();
    lida.resolve(await resposta.text());
    await solto.promise;
    const json = campos && { ...((await resposta.json()) as object), ...campos };
    await rota.fulfill({ response: resposta, json });
  });
  return {
    lida: lida.promise,
    soltar: () => {
      segurando = false;
      solto.resolve();
    },
  };
}

/**
 * Deixa as animações quase paradas, para o teste usar a tela no meio de uma saída. Devolve a função que
 * traz o ritmo normal.
 */
export async function emCameraLenta(page: Page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Animation.enable");
  await cdp.send("Animation.setPlaybackRate", { playbackRate: 0.01 });
  return () => cdp.send("Animation.setPlaybackRate", { playbackRate: 1 });
}

/**
 * Os avisos com o desfazer não somem sozinhos nesta página: a espera de 5 s deles não termina. É para os
 * testes de lugar e de alcance, que não dependem dela. Tem de vir antes de `entrar`.
 */
export async function semPrazoNosAvisos(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const esperar = globalThis.setTimeout;
    const semOsCinco = (fazer: TimerHandler, ms?: number, ...partes: unknown[]) =>
      ms === 5_000 ? 0 : esperar(fazer, ms, ...partes);
    globalThis.setTimeout = semOsCinco as typeof setTimeout;
  });
}

/**
 * Os lugares por onde o elemento passa, um por quadro, daqui até a função devolvida ser chamada. Um só, se
 * ele não se mexe nem no meio de uma animação.
 */
export async function porOndePassa(alvo: Locator): Promise<() => Promise<string[]>> {
  const vistos = await alvo.evaluateHandle((no) => {
    const lugares = new Set<string>();
    const olhar = () => {
      const { x, y, width, height } = no.getBoundingClientRect();
      lugares.add(`x ${x}, y ${y}, ${width} × ${height}`);
      requestAnimationFrame(olhar);
    };
    olhar();
    return lugares;
  });
  return () => vistos.evaluate((lugares) => [...lugares]);
}

/**
 * Entra com um usuário só deste teste. Os testes rodam juntos contra o mesmo mock: com um só, as
 * conversas que uns criam empurrariam as mais antigas para fora da primeira página da lista dos outros.
 */
export async function entrar(page: Page, usuario = `${USUARIO_MOCK}+${randomUUID()}`): Promise<void> {
  await fixarRelogio(page);
  await page.goto("/login");
  await page.getByLabel("Usuário").fill(usuario);
  await page.getByLabel("Senha").fill(SENHA_MOCK);
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page.getByRole("heading", { name: "O que você quer verificar?" })).toBeVisible();
}

/** Abre a conversa e espera a resposta aparecer. */
export async function abrirConversa(page: Page, id: string): Promise<void> {
  await page.goto(`/conversas/${id}`);
  await expect(page.getByRole("article").first()).toBeVisible();
}

/** Cria o link público direto na API, sem a tela participar. Devolve o token. */
export async function criarLink(page: Page, id: string): Promise<string> {
  const { csrf_token } = (await (await page.request.get("/api/v1/sessao")).json()) as { csrf_token: string };
  const resposta = await page.request.post(`/api/v1/conversas/${id}/compartilhar`, {
    headers: { "X-CSRF-Token": csrf_token },
  });
  return ((await resposta.json()) as { token: string }).token;
}

/** O status com que o endereço abre para quem não tem sessão. Só o pedido: a página tem teste próprio. */
export async function abreSemSessao(browser: Browser, endereco: string): Promise<number> {
  const contexto = await browser.newContext();
  const resposta = await contexto.request.get(endereco);
  await contexto.close();
  return resposta.status();
}

/**
 * Leva direto ao fim todo fade e toda transição, os de agora e os que começarem, até ser parado. Os
 * pontos do andamento e os esqueletos se repetem para sempre, e ficam como estão.
 */
async function semMovimento(page: Page): Promise<() => Promise<void>> {
  const parar = await page.evaluateHandle(() => {
    let quadro = 0;
    const irAoFim = () => {
      for (const animacao of document.getAnimations()) {
        const temFim = animacao.effect?.getComputedTiming().endTime !== Infinity;
        if (temFim && animacao.playState === "running") animacao.finish();
      }
      quadro = requestAnimationFrame(irAoFim);
    };
    irAoFim();
    return () => cancelAnimationFrame(quadro);
  });
  return () => parar.evaluate((cancelar) => cancelar());
}

/**
 * Violações de acessibilidade (WCAG 2.1 A e AA, contraste incluído) na tela como está, sem quadros
 * de passagem: no meio de um fade, o contraste do texto não é o que a pessoa lê. Um fade pode começar
 * durante a varredura, como o da conversa que entra na lista.
 *
 * A varredura é uma só: o que ela acusa vale, mesmo que a tela mude logo depois.
 */
export async function violacoes(page: Page): Promise<string[]> {
  const parar = await semMovimento(page);
  try {
    const varredura = new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]);
    const { violations } = await varredura.analyze();
    return violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
  } finally {
    await parar();
  }
}

/**
 * Os cabeçalhos de segurança de uma página: a política de conteúdo com o nonce da requisição e os
 * fixos. `origem` é a política de origem esperada (a do link público é mais estrita).
 */
export function conferirCabecalhos(
  cabecalhos: Record<string, string>,
  { origem = "strict-origin-when-cross-origin" }: { origem?: string } = {},
): void {
  const politica = cabecalhos["content-security-policy"] ?? "";
  const scripts = politica.split(";").find((diretiva) => diretiva.trim().startsWith("script-src")) ?? "";
  expect(scripts.trim()).toMatch(/^script-src 'self' 'nonce-[A-Za-z0-9+/]+={0,2}' 'strict-dynamic'$/);
  expect(politica).toContain("frame-ancestors 'none'");
  expect(politica).toContain("object-src 'none'");
  expect(cabecalhos["x-frame-options"]).toBe("DENY");
  expect(cabecalhos["x-content-type-options"]).toBe("nosniff");
  expect(cabecalhos["referrer-policy"]).toBe(origem);
  expect(cabecalhos["strict-transport-security"]).toBe("max-age=63072000");
  expect(cabecalhos["permissions-policy"]).toContain("camera=()");
  expect(cabecalhos["x-robots-tag"]).toBe("noindex, nofollow");
}

/**
 * O que o leitor de tela ouve daqui em diante, na ordem. A região dos avisos tem de já estar na árvore
 * de acessibilidade, vazia: com `display: none` ela só entraria junto com o texto, e o jsdom não vê
 * isso. Quem escuta é este mesmo nó: se a tela seguinte trouxesse outro, nada seria ouvido.
 */
export async function ouvirAnuncios(page: Page): Promise<() => Promise<string[]>> {
  const regiao = page.getByRole("status").and(page.locator("[aria-live]"));
  await expect(regiao).toBeEmpty();
  const ouvidos = await regiao.evaluateHandle((no) => {
    const textos: string[] = [];
    new MutationObserver((mudancas) => {
      for (const { addedNodes } of mudancas)
        for (const novo of addedNodes) textos.push(novo.textContent ?? "");
    }).observe(no, { childList: true, subtree: true });
    return textos;
  });
  return () => ouvidos.jsonValue();
}

/**
 * Quem diz este texto daqui em diante: o papel de cada região viva em que ele entra, na página inteira. Só
 * conta a que está na árvore de acessibilidade: a inerte, a que não aparece e a que está atrás de um
 * diálogo não falam.
 */
export async function quemDiz(page: Page, texto: string): Promise<() => Promise<string[]>> {
  const papeis = await page.evaluateHandle((procurado) => {
    const VIVAS = '[role="alert"], [role="status"], [aria-live]';
    const ditos: string[] = [];
    const ouvir = (regiao: Element, no: Node) => {
      const naArvore = !regiao.closest('[inert], [aria-hidden="true"]') && regiao.checkVisibility();
      if (naArvore && no.textContent?.includes(procurado)) ditos.push(regiao.role ?? "");
    };
    new MutationObserver((mudancas) => {
      for (const { type, target, addedNodes } of mudancas) {
        const dentroDe = (target instanceof Element ? target : target.parentElement)?.closest(VIVAS);
        for (const no of type === "characterData" ? [target] : addedNodes) {
          if (dentroDe) ouvir(dentroDe, no);
          else if (no instanceof Element)
            for (const regiao of [no, ...no.querySelectorAll(VIVAS)])
              if (regiao.matches(VIVAS)) ouvir(regiao, regiao);
        }
      }
    }).observe(document.body, { childList: true, characterData: true, subtree: true });
    return ditos;
  }, texto);
  return () => papeis.jsonValue();
}
