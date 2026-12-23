import type { CorpoErro, Sessao } from "./tipos";

/** Prefixo do proxy do Next (src/app/api/[...path]): o navegador só fala com o domínio do web. */
const BASE = "/api";
const MUTACOES = new Set(["POST", "PATCH", "DELETE"]);

export class ErroApi extends Error {
  readonly status: number;
  readonly codigo: string;
  readonly requestId: string | null;
  /** Segundos do `Retry-After`, quando a API manda (429). */
  readonly tentarEmSegundos: number | null;

  constructor(
    status: number,
    codigo: string,
    mensagem: string,
    extras: { requestId?: string | null; tentarEmSegundos?: number | null } = {},
  ) {
    super(mensagem);
    this.name = "ErroApi";
    this.status = status;
    this.codigo = codigo;
    this.requestId = extras.requestId ?? null;
    this.tentarEmSegundos = extras.tentarEmSegundos ?? null;
  }
}

// O token de CSRF vive só na memória da aba: nunca em storage nem em cookie legível.
let csrfToken: string | null = null;

export function definirCsrf(token: string | null): void {
  csrfToken = token;
}

interface Opcoes {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  corpo?: unknown;
  signal?: AbortSignal;
  /** Valor do header `Accept`. O padrão é JSON; o chat pede `text/event-stream`. */
  aceita?: string;
}

async function paraErro(resposta: Response): Promise<ErroApi> {
  let codigo = `http_${resposta.status}`;
  let mensagem = "Não foi possível concluir a operação.";
  let requestId: string | null = null;
  try {
    const corpo = (await resposta.json()) as Partial<CorpoErro>;
    if (typeof corpo.error?.code === "string") codigo = corpo.error.code;
    if (typeof corpo.error?.message === "string") mensagem = corpo.error.message;
    if (typeof corpo.error?.request_id === "string") requestId = corpo.error.request_id;
  } catch {
    // Corpo vazio ou que não é JSON: ficam o código e a mensagem genéricos.
  }
  const espera = Number(resposta.headers.get("Retry-After"));
  return new ErroApi(resposta.status, codigo, mensagem, {
    requestId,
    tentarEmSegundos: Number.isFinite(espera) && espera > 0 ? Math.ceil(espera) : null,
  });
}

async function enviar(
  caminho: string,
  { method = "GET", corpo, signal, aceita = "application/json" }: Opcoes,
): Promise<Response> {
  const headers = new Headers({ Accept: aceita });
  if (corpo !== undefined) headers.set("Content-Type", "application/json");
  if (MUTACOES.has(method) && csrfToken) headers.set("X-CSRF-Token", csrfToken);
  return fetch(`${BASE}${caminho}`, {
    method,
    headers,
    body: corpo === undefined ? undefined : JSON.stringify(corpo),
    signal,
    credentials: "same-origin",
    cache: "no-store",
  });
}

/** Lê a sessão e guarda o token de CSRF. Lança `ErroApi` 401 quando não há sessão. */
export async function lerSessao(signal?: AbortSignal): Promise<Sessao> {
  const resposta = await enviar("/v1/sessao", { signal });
  if (!resposta.ok) throw await paraErro(resposta);
  const sessao = (await resposta.json()) as Sessao;
  definirCsrf(sessao.csrf_token);
  return sessao;
}

/**
 * Chamada à API que devolve a resposta sem ler o corpo (o chat o lê em stream). Em 403
 * `csrf_invalido`, renova o token com GET /v1/sessao e repete UMA vez (o token é estável durante
 * a sessão; só falta depois de recarregar a página). Resposta de erro vira `ErroApi`.
 */
export async function pedir(caminho: string, opcoes: Opcoes = {}): Promise<Response> {
  let resposta = await enviar(caminho, opcoes);
  if (resposta.status === 403 && MUTACOES.has(opcoes.method ?? "GET")) {
    const erro = await paraErro(resposta);
    if (erro.codigo !== "csrf_invalido") throw erro;
    await lerSessao(opcoes.signal);
    resposta = await enviar(caminho, opcoes);
  }
  if (!resposta.ok) throw await paraErro(resposta);
  return resposta;
}

/** Chamada JSON à API, com a mesma regra de CSRF de `pedir`. */
export async function api<T>(caminho: string, opcoes: Opcoes = {}): Promise<T> {
  const resposta = await pedir(caminho, opcoes);
  if (resposta.status === 204) return undefined as T;
  return (await resposta.json()) as T;
}

/**
 * Vai ao login com navegação COMPLETA, de propósito: recarregar a página é o que garante que
 * nada do usuário anterior (cache de consultas, token de CSRF) sobra na memória da aba.
 */
export function irParaLogin(): void {
  if (window.location.pathname === "/login") return;
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- ver acima
  window.location.assign("/login");
}

export function sessaoExpirou(erro: unknown): boolean {
  return erro instanceof ErroApi && erro.status === 401 && erro.codigo === "sessao_necessaria";
}
