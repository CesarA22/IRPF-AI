/**
 * A pergunta e a resposta no ambiente de development, com a API e o grafo de lá. Só a pedido, fora do CI:
 *
 *   railway run -e development -s api -- pnpm e2e:development
 *
 * É um roteiro próprio, e não um teste do Playwright: o executor de testes grava em arquivo e escreve no
 * terminal a mensagem do erro, e a de um pedido que falha traz o endereço, o cookie da sessão e o token
 * de CSRF. Daqui só saem o nome da etapa e, quando a API respondeu, o código HTTP.
 */
import type { Request } from "@playwright/test";
import type { Conversa, Sessao } from "../src/lib/api/tipos.ts";

/** Por quanto tempo procurar, na limpeza, a conversa de um envio que a API não confirmou. */
const JANELA_MS = Number(process.env.E2E_JANELA_MS) || 30_000;

/** O que pode aparecer no terminal sobre uma falha: um texto daqui, nunca o do erro de origem. */
class Motivo extends Error {}
/** A etapa falhou, e isso já foi escrito. */
class EtapaFalhou extends Error {}

function falhou(texto: string): void {
  console.log(`FALHOU  ${texto}`);
  process.exitCode = 1;
}

/** O que escapa das etapas também não sai como veio. */
function relatar(erro: unknown): void {
  if (!(erro instanceof EtapaFalhou)) falhou("erro fora das etapas");
}
// Sem isto, o Node escreveria por inteiro o erro de uma promessa ou de um evento solto.
process.on("uncaughtException", relatar);

async function etapa<T>(nome: string, acao: () => T | Promise<T>): Promise<T> {
  try {
    const resultado = await acao();
    console.log(`ok      ${nome}`);
    return resultado;
  } catch (erro) {
    falhou(erro instanceof Motivo ? `${nome}: ${erro.message}` : nome);
    throw new EtapaFalhou();
  }
}

function lerVariaveis() {
  const ler = (nome: string): string => {
    const valor = process.env[nome] ?? "";
    if (valor.trim() === "") throw new Motivo(`falta ${nome}`);
    return valor;
  };
  if (ler("RAILWAY_ENVIRONMENT_NAME") !== "development") throw new Motivo("elas não são de development");
  const host = ler("RAILWAY_SERVICE_WEB_URL");
  if (!/^[a-z0-9.-]+(:\d+)?$/i.test(host)) throw new Motivo("RAILWAY_SERVICE_WEB_URL não é um domínio");
  // Sem criptografia, só dentro da própria máquina: é como os testes deste arquivo rodam.
  const endereco = `${/^localhost:\d+$/.test(host) ? "http" : "https"}://${host}`;
  return { endereco, usuario: ler("APP_USER"), senha: ler("APP_PASSWORD") };
}

/** Uma conversa que o app pediu para criar. A API pode ter recusado, ou não ter respondido ainda. */
interface Pedida {
  conversa: string;
  turno: string;
  /** Os envios sem resposta da API: ela ainda pode criar a conversa por causa de um deles. */
  semConfirmacao: Set<Request>;
}

async function rodar(): Promise<void> {
  const { endereco, usuario, senha } = await etapa("conferir as variáveis", lerVariaveis);
  // Com DEBUG=pw:*, o Playwright escreveria cada pedido no terminal. Ele lê a variável ao ser carregado.
  delete process.env.DEBUG;
  const { chromium, expect, request } = await import("@playwright/test");
  const ver = expect.configure({ timeout: 15_000 });
  const api = await request.newContext({ baseURL: `${endereco}/api/v1/`, maxRedirects: 0 });

  const pedir = async (
    metodo: string,
    caminho: string,
    esperados: number[],
    opcoes: { data?: object; headers?: Record<string, string> } = {},
  ) => {
    const resposta = await api.fetch(caminho, { method: metodo, ...opcoes });
    if (!esperados.includes(resposta.status())) throw new Motivo(`a API respondeu ${resposta.status()}`);
    return resposta;
  };

  const pedidas = new Map<string, Pedida>();

  async function verificar(): Promise<void> {
    const navegador = await etapa("abrir o navegador", () => chromium.launch());
    try {
      const pagina = await etapa("abrir a tela inicial", async () => {
        const contexto = await navegador.newContext({
          baseURL: endereco,
          storageState: await api.storageState(),
          viewport: { width: 1440, height: 900 },
          locale: "pt-BR",
          timezoneId: "America/Sao_Paulo",
          colorScheme: "dark",
        });
        const nova = await contexto.newPage();
        nova.on("request", (pedido) => {
          if (pedido.method() !== "POST" || new URL(pedido.url()).pathname !== "/api/v1/chat") return;
          const corpo = pedido.postDataJSON() as Record<string, unknown>;
          if (corpo.nova_conversa !== true) return;
          const [conversa, turno] = [String(corpo.conversation_id), String(corpo.turno_id)];
          const chave = `${conversa}:${turno}`;
          const pedida = pedidas.get(chave) ?? { conversa, turno, semConfirmacao: new Set() };
          pedidas.set(chave, pedida);
          pedida.semConfirmacao.add(pedido);
        });
        nova.on("response", (resposta) => {
          // Um 5xx pode ser da borda, com o pedido ainda a caminho da API: não confirma nada.
          if (resposta.status() >= 500) return;
          for (const { semConfirmacao } of pedidas.values()) semConfirmacao.delete(resposta.request());
        });
        await nova.goto("/");
        // Com a sessão lida, o app já tem o token de CSRF para o envio.
        await ver(nova.getByRole("button", { name: "Sair" })).toBeVisible();
        return nova;
      });

      const resposta = pagina.getByRole("article", { name: "Resposta do assistente" });
      await etapa("enviar a pergunta", async () => {
        const campo = pagina.getByRole("textbox", { name: "Pergunta" });
        await campo.fill("Quais tipos de ativo existem e quais contribuintes os usam?");
        const [pedido] = await Promise.all([
          pagina.waitForRequest((um) => um.method() === "POST" && um.url().endsWith("/api/v1/chat")),
          campo.press("Enter"),
        ]);
        const recebida = await pedido.response();
        if (recebida === null) throw new Motivo("a API não respondeu");
        if (recebida.status() !== 200) throw new Motivo(`a API respondeu ${recebida.status()}`);
        await pagina.waitForURL(/\/conversas\/[0-9a-f]{32}$/);
      });

      await etapa("receber a resposta com tabela", async () => {
        await ver(resposta).toBeVisible({ timeout: 60_000 });
        await ver(resposta.getByRole("table")).toBeVisible();
      });

      await etapa("abrir a fonte 1 pelo marcador", async () => {
        const marcador = resposta.getByRole("button", { name: /^Fonte 1: / }).first();
        const nome = ((await marcador.getAttribute("aria-label")) ?? "").replace(/^Fonte 1: [^,]+, /, "");
        await marcador.click();
        const fonte = pagina
          .getByRole("complementary", { name: "Fontes da resposta" })
          .locator('[aria-current="true"]');
        await ver(fonte.getByRole("heading")).toHaveText(nome);
      });

      await etapa("marcar a conversa na lista", async () => {
        const lista = pagina.getByRole("navigation", { name: "Conversas" });
        await ver(lista.locator('[aria-current="page"]')).toHaveCount(1);
      });

      await etapa("recarregar e ver a mesma resposta", async () => {
        const antes = await resposta.innerText();
        await pagina.reload();
        await ver(resposta).toBeVisible();
        if ((await resposta.innerText()) !== antes) throw new Motivo("o texto mudou");
      });
    } finally {
      await navegador.close().catch(() => undefined);
    }
  }

  const { csrf_token } = await etapa("entrar", async () => {
    const resposta = await pedir("POST", "sessao", [200], { data: { usuario, senha } });
    return (await resposta.json()) as Sessao;
  });
  const comCsrf = { headers: { "X-CSRF-Token": csrf_token } };

  /** Apaga a conversa, se ela existe e nasceu deste turno. */
  async function apagar({ conversa, turno, semConfirmacao }: Pedida): Promise<void> {
    const caminho = `conversas/${conversa}`;
    const fim = Date.now() + JANELA_MS;
    for (;;) {
      const lida = await api.get(caminho).catch(() => null);
      if (lida?.status() === 200) {
        // A API recusa o id que já é de outra conversa. Só a que nasceu deste turno é deste roteiro.
        const { mensagens } = (await lida.json()) as Conversa;
        if (mensagens[0]?.turno_id !== turno) return;
        await pedir("DELETE", caminho, [200], comCsrf);
        await pedir("GET", caminho, [404]);
        return;
      }
      const naoExiste = lida?.status() === 404;
      if (naoExiste && semConfirmacao.size === 0) return;
      if (Date.now() >= fim) {
        if (naoExiste) throw new Motivo("o envio ficou sem confirmação, e a conversa ainda pode surgir");
        throw new Motivo(lida === null ? "a API não respondeu" : `a API respondeu ${lida.status()}`);
      }
      await new Promise((resolver) => setTimeout(resolver, 1000));
    }
  }

  // Tudo o que vem depois do login é tentado até o fim: uma falha não impede a limpeza seguinte.
  await verificar().catch(relatar);
  for (const pedida of pedidas.values()) {
    await etapa("apagar o que o roteiro criou", () => apagar(pedida)).catch(relatar);
  }
  await etapa("encerrar a sessão", () => pedir("DELETE", "sessao", [204], comCsrf)).catch(relatar);
}

await rodar().catch(relatar);
