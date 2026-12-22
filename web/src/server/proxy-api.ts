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
 * - o IP do cliente vai num `X-Forwarded-For` de um único valor: o último da cadeia, que é
 *   o que a borda acrescentou. O que o cliente escrever no header é descartado.
 */

const ROTAS_PERMITIDAS = ["v1/sessao", "v1/conversas", "v1/chat", "v1/compartilhados"] as const;
const METODOS = new Set(["GET", "POST", "PATCH", "DELETE"]);
const SEGMENTO_VALIDO = /^[A-Za-z0-9_~-]+$/;
const HEADERS_DE_IDA = ["accept", "content-type", "cookie", "origin", "x-csrf-token", "x-request-id"];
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
  fetch?: typeof fetch;
}

function erro(status: number, code: string, message: string): Response {
  return Response.json({ error: { code, message } }, { status });
}

function caminhoPermitido(segmentos: readonly string[]): string | null {
  if (segmentos.length === 0 || !segmentos.every((s) => SEGMENTO_VALIDO.test(s))) return null;
  const caminho = segmentos.join("/");
  const permitido = ROTAS_PERMITIDAS.some((r) => caminho === r || caminho.startsWith(`${r}/`));
  return permitido ? caminho : null;
}

export function ipDoCliente(xForwardedFor: string | null): string | null {
  const cadeia = (xForwardedFor ?? "")
    .split(",")
    .map((parte) => parte.trim())
    .filter(Boolean);
  return cadeia.at(-1) ?? null;
}

async function lerCorpo(request: Request): Promise<ArrayBuffer | Response | undefined> {
  if (request.method === "GET") return undefined;
  if (Number(request.headers.get("content-length") ?? 0) > LIMITE_DO_CORPO) {
    return erro(413, "payload_too_large", "A requisição é grande demais.");
  }
  const corpo = await request.arrayBuffer();
  if (corpo.byteLength > LIMITE_DO_CORPO) {
    return erro(413, "payload_too_large", "A requisição é grande demais.");
  }
  return corpo.byteLength > 0 ? corpo : undefined;
}

export async function repassar(
  request: Request,
  segmentos: readonly string[],
  { apiUrl, fetch: buscar = fetch }: Dependencias,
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
  const ip = ipDoCliente(request.headers.get("x-forwarded-for"));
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
  for (const cookie of resposta.headers.getSetCookie()) saida.append("set-cookie", cookie);
  return new Response(resposta.body, { status: resposta.status, headers: saida });
}
