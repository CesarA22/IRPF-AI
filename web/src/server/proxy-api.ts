/**
 * Repasse do navegador para a API pela rede privada.
 *
 * Por que route handler e não `rewrites()`: medido no Next 16.5 com `next start`, a compressão
 * do próprio Next segura a resposta repassada por rewrite (o SSE do /v1/chat chegava inteiro
 * só no fim). Aqui o corpo é repassado em stream e cada evento sai na hora.
 *
 * O que este módulo garante:
 * - só os prefixos de `ROTAS_PERMITIDAS` saem pelo domínio do web (o resto da API não);
 * - só os headers das duas listas atravessam, na ida e na volta;
 * - de cookie, só o de sessão: na ida vai só `irpf_sessao`, e na volta só o `Set-Cookie` dele;
 * - o corpo é lido em pedaços e a leitura para ao passar do teto, com ou sem `Content-Length`;
 * - toda resposta sai com `Cache-Control`: o da API, ou `no-store` se ela não mandar;
 * - o IP do cliente vai num `X-Forwarded-For` de um único valor, o que o proxy confiável
 *   acrescentou. O que o cliente escrever no header é descartado.
 */
import { conferirCadeia, cookieDeSessao, ehCookieDeSessao, ipDoCliente } from "./sessao";

const ROTAS_PERMITIDAS = ["v1/sessao", "v1/conversas", "v1/chat", "v1/compartilhados"] as const;
const METODOS = new Set(["GET", "POST", "PATCH", "DELETE"]);
const SEGMENTO_VALIDO = /^[A-Za-z0-9_~-]+$/;
// O cookie não está aqui: ele é montado à parte, só com o de sessão.
const HEADERS_DE_IDA = ["accept", "content-type", "origin", "x-csrf-token", "x-request-id"];
const HEADERS_DE_VOLTA = [
  "cache-control",
  "content-type",
  "retry-after",
  "x-accel-buffering",
  "x-conversation-id",
  "x-request-id",
  "x-turno-id",
];

/** A pergunta tem teto de 20 mil caracteres na API; 64 KiB cobre com folga. */
export const LIMITE_DO_CORPO = 64 * 1024;
/** Teto de espera pela API. O chat tem prazo próprio, bem menor que isto. */
const PRAZO_MS = 120_000;

interface Dependencias {
  /** `API_INTERNAL_URL`, sem barra no fim. Lida em runtime, a cada requisição. */
  apiUrl: string | undefined;
  /** Proxies confiáveis na frente do web (`TRUSTED_PROXY_HOPS`). Padrão: 1. */
  saltosConfiaveis?: number;
  fetch?: typeof fetch;
}

function erro(status: number, code: string, message: string): Response {
  return Response.json({ error: { code, message } }, { status, headers: { "cache-control": "no-store" } });
}

function grandeDemais(): Response {
  return erro(413, "payload_too_large", "A requisição é grande demais.");
}

function caminhoPermitido(segmentos: readonly string[]): string | null {
  if (segmentos.length === 0 || !segmentos.every((s) => SEGMENTO_VALIDO.test(s))) return null;
  const caminho = segmentos.join("/");
  const permitido = ROTAS_PERMITIDAS.some((r) => caminho === r || caminho.startsWith(`${r}/`));
  return permitido ? caminho : null;
}

/**
 * Lê o corpo em pedaços e para assim que ele passa do teto. O `Content-Length` só adianta a
 * recusa: ele pode faltar ou mentir, e esta rota atende também quem não tem sessão.
 */
async function lerCorpo(request: Request): Promise<Uint8Array<ArrayBuffer> | Response | undefined> {
  if (request.method === "GET" || request.body === null) return undefined;
  if (Number(request.headers.get("content-length") ?? 0) > LIMITE_DO_CORPO) return grandeDemais();

  const leitor = request.body.getReader();
  const pedacos: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await leitor.read();
    if (done) break;
    total += value.byteLength;
    if (total > LIMITE_DO_CORPO) {
      await leitor.cancel().catch(() => undefined);
      return grandeDemais();
    }
    pedacos.push(value);
  }
  if (total === 0) return undefined;

  const corpo = new Uint8Array(total);
  let posicao = 0;
  for (const pedaco of pedacos) {
    corpo.set(pedaco, posicao);
    posicao += pedaco.byteLength;
  }
  return corpo;
}

export async function repassar(
  request: Request,
  segmentos: readonly string[],
  { apiUrl, saltosConfiaveis = 1, fetch: buscar = fetch }: Dependencias,
): Promise<Response> {
  if (!METODOS.has(request.method)) {
    return erro(405, "method_not_allowed", "Método não permitido.");
  }
  const caminho = caminhoPermitido(segmentos);
  if (caminho === null) return erro(404, "not_found", "Rota não encontrada.");
  if (!apiUrl) {
    console.error("proxy_api: API_INTERNAL_URL não está definida");
    return erro(502, "api_indisponivel", "O serviço está indisponível no momento.");
  }

  const corpo = await lerCorpo(request);
  if (corpo instanceof Response) return corpo;

  const headers = new Headers();
  for (const nome of HEADERS_DE_IDA) {
    const valor = request.headers.get(nome);
    if (valor !== null) headers.set(nome, valor);
  }
  const sessao = cookieDeSessao(request.headers.get("cookie"));
  if (sessao !== null) headers.set("cookie", sessao);
  conferirCadeia(request.headers.get("x-forwarded-for"), saltosConfiaveis);
  const ip = ipDoCliente(request.headers.get("x-forwarded-for"), saltosConfiaveis);
  if (ip !== null) headers.set("x-forwarded-for", ip);

  let resposta: Response;
  try {
    resposta = await buscar(`${apiUrl}/${caminho}${new URL(request.url).search}`, {
      method: request.method,
      headers,
      body: corpo,
      redirect: "manual",
      cache: "no-store",
      // Cliente desconectou (botão parar): a conexão com a API fecha e o agente é cancelado.
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(PRAZO_MS)]),
    });
  } catch {
    if (request.signal.aborted) return new Response(null, { status: 499 });
    // Sem detalhe da falha: nem a URL interna nem a causa vão para o navegador ou para o log.
    console.error("proxy_api: a API não respondeu");
    return erro(502, "api_indisponivel", "O serviço está indisponível no momento.");
  }

  const saida = new Headers();
  for (const nome of HEADERS_DE_VOLTA) {
    const valor = resposta.headers.get(nome);
    if (valor !== null) saida.set(nome, valor);
  }
  // Resposta de sessão, de conversa e de chat é de um usuário só: sem ordem da API, ninguém guarda.
  if (!saida.has("cache-control")) saida.set("cache-control", "no-store");
  for (const cookie of resposta.headers.getSetCookie()) {
    if (ehCookieDeSessao(cookie)) saida.append("set-cookie", cookie);
  }
  return new Response(resposta.body, { status: resposta.status, headers: saida });
}
