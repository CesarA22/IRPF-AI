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

/** Para `evaluate`: o elemento está com o foco e mostra o anel dele. */
export const comAnel = (elemento: Element): boolean => elemento.matches(":focus-visible");

type Caixa = NonNullable<Awaited<ReturnType<Locator["boundingBox"]>>>;
type Ponto = Pick<Caixa, "x" | "y">;

/** Para `evaluate`: nada cobre o meio do elemento. */
const aoAlcance = (no: Element) => {
  const { x, y, width, height } = no.getBoundingClientRect();
  return no.contains(document.elementFromPoint(x + width / 2, y + height / 2));
};

/**
 * Onde o elemento está, com ele já parado e nada na frente. Só olha: o ensaio de um `hover` deixaria o mouse
 * nele, e no celular não há mouse.
 */
export async function caixaDe(alvo: Locator): Promise<Caixa> {
  await alvo.scrollIntoViewIfNeeded();
  await expect.poll(() => alvo.evaluate(aoAlcance)).toBe(true);
  return (await alvo.boundingBox())!;
}
/** O meio do elemento, com ele já parado. */
export async function meioDe(alvo: Locator): Promise<Ponto> {
  const { x, y, width, height } = await caixaDe(alvo);
  return { x: x + width / 2, y: y + height / 2 };
}

const meio = ({ y, height }: Caixa) => y + height / 2;

/** Um ponto que é dos dois. Eles têm de estar na mesma altura. */
export function pontoDosDois(um: Caixa, outro: Caixa): Ponto {
  expect(Math.abs(meio(um) - meio(outro))).toBeLessThan(outro.height / 4);
  const [de, ate] = [Math.max(um.x, outro.x), Math.min(um.x + um.width, outro.x + outro.width)];
  expect(ate - de).toBeGreaterThan(8);
  return { x: (de + ate) / 2, y: meio(outro) };
}

/**
 * Abre o menu da conversa com a ação dela em cima do alvo, rolando a lista o que faltar, e devolve um ponto
 * que é dos dois.
 */
export async function abrirMenuSobre(
  page: Page,
  conversa: string,
  acao: string,
  alvo: Caixa,
): Promise<Ponto> {
  const opcoes = page.getByRole("button", { name: `Opções de ${conversa}` });
  const item = page.getByRole("menuitem", { name: acao, exact: true });
  await opcoes.click();
  const falta = meio(await caixaDe(item)) - meio(alvo);
  await page.keyboard.press("Escape");
  await opcoes.evaluate((no, quanto) => {
    let rola = no.parentElement!;
    while (getComputedStyle(rola).overflowY !== "auto") rola = rola.parentElement!;
    rola.scrollTop += quanto;
  }, falta);
  await opcoes.click();
  return pontoDosDois(await caixaDe(item), alvo);
}

export type Ponteiro = "touch" | "mouse" | "pen";

/**
 * Um dedo, um mouse ou uma caneta, neste ponto, esteja o que estiver nele. `quando` é a hora que o evento diz
 * ter: é por ela que a tela reconhece um duplo, e não pelo que a máquina demorou entre dois passos do teste.
 */
export async function usarPonteiro(page: Page, tipo: Ponteiro, button: "left" | "right" = "left") {
  const cdp = await page.context().newCDPSession(page);
  const enviar = (fase: "Pressed" | "Moved" | "Released", { x, y }: Ponto, quando: number) => {
    const timestamp = quando / 1_000;
    if (tipo === "touch") {
      const type = ({ Pressed: "touchStart", Moved: "touchMove", Released: "touchEnd" } as const)[fase];
      return cdp.send("Input.dispatchTouchEvent", {
        type,
        touchPoints: fase === "Released" ? [] : [{ x, y }],
        timestamp,
      });
    }
    const buttons = fase === "Released" ? 0 : { left: 1, right: 2 }[button];
    const comum = { x, y, button, buttons, clickCount: 1, pointerType: tipo, timestamp } as const;
    return cdp.send("Input.dispatchMouseEvent", { type: `mouse${fase}`, ...comum });
  };

  const pressionar = (ponto: Ponto, quando: number) => enviar("Pressed", ponto, quando);
  /** Espera a página receber o clique, mesmo que a tela o recuse: o do toque chega depois de o dedo sair. */
  async function soltar(ponto: Ponto, quando: number, ate: "click" | "pointerup" | "touchend" = "click") {
    const chegada = await page.evaluateHandle((evento) => {
      const espera = Promise.withResolvers<void>();
      window.addEventListener(evento, () => espera.resolve(), { capture: true, once: true });
      return espera;
    }, ate);
    await enviar("Released", ponto, quando);
    await chegada.evaluate(({ promise }) => promise);
  }
  return {
    pressionar,
    soltar,
    async clicar(ponto: Ponto, quando: number) {
      await pressionar(ponto, quando);
      await soltar(ponto, quando);
    },
    /** Pressiona em um ponto e vai até o outro, sem soltar. */
    async arrastar(de: Ponto, ate: Ponto, quando: number) {
      await pressionar(de, quando);
      for (const parte of [0.25, 0.5, 0.75, 1]) {
        const ponto = { x: de.x + (ate.x - de.x) * parte, y: de.y + (ate.y - de.y) * parte };
        await enviar("Moved", ponto, quando);
      }
    },
  };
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
