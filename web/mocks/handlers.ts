/**
 * Handlers MSW fiéis ao contrato das issues #59 e #60. Usados em dois lugares:
 * - nos testes do Vitest, com `setupServer` (msw/node);
 * - no servidor de mock (mocks/servidor.ts), que fica atrás do proxy do Next em dev e no e2e.
 */
import { http, HttpResponse, type RequestHandler } from "msw";
import { conversaDeExemplo, conversasDeExemplo } from "./dados.ts";

export const USUARIO_MOCK = "consultor";
export const SENHA_MOCK = "irpf-demo";
export const CSRF_MOCK = "csrf-de-mock";
const COOKIE = "irpf_sessao";
const VALOR_DO_COOKIE = "sessao-de-mock";
const LIMITE_DE_FALHAS = 5;

interface Opcoes {
  /** Instante de referência das datas. Fixo nas capturas, para os grupos não mudarem. */
  agora?: () => Date;
  /** `sempre`: dispensa o cookie (testes de componente). `cookie`: exige login, como a API. */
  sessao?: "sempre" | "cookie";
}

function erro(status: number, code: string, message: string, headers?: HeadersInit) {
  return HttpResponse.json({ error: { code, message, request_id: "req-mock" } }, { status, headers });
}

export function criarHandlers({
  agora = () => new Date(),
  sessao = "cookie",
}: Opcoes = {}): RequestHandler[] {
  let falhasDeLogin = 0;

  const semSessao = (cookies: Record<string, string>) =>
    sessao === "cookie" && cookies[COOKIE] !== VALOR_DO_COOKIE
      ? erro(401, "sessao_necessaria", "Entre para continuar.")
      : null;

  const semCsrf = (request: Request) =>
    request.headers.get("x-csrf-token") === CSRF_MOCK
      ? null
      : erro(403, "csrf_invalido", "Token de CSRF ausente ou inválido.");

  return [
    http.post("*/v1/sessao", async ({ request }) => {
      if (falhasDeLogin >= LIMITE_DE_FALHAS) {
        return erro(429, "muitas_tentativas", "Muitas tentativas. Aguarde antes de tentar de novo.", {
          "Retry-After": "30",
        });
      }
      const corpo = (await request.json()) as { usuario?: unknown; senha?: unknown };
      if (corpo.usuario !== USUARIO_MOCK || corpo.senha !== SENHA_MOCK) {
        falhasDeLogin += 1;
        return erro(401, "credenciais_invalidas", "Usuário ou senha incorretos.");
      }
      falhasDeLogin = 0;
      return HttpResponse.json(
        { usuario: USUARIO_MOCK, csrf_token: CSRF_MOCK },
        {
          headers: {
            // Cookie de sessão, sem Max-Age: a validade é do servidor.
            "Set-Cookie": `${COOKIE}=${VALOR_DO_COOKIE}; HttpOnly; Secure; SameSite=Lax; Path=/`,
          },
        },
      );
    }),

    http.get("*/v1/sessao", ({ cookies }) => {
      return semSessao(cookies) ?? HttpResponse.json({ usuario: USUARIO_MOCK, csrf_token: CSRF_MOCK });
    }),

    http.delete("*/v1/sessao", ({ request, cookies }) => {
      return (
        semSessao(cookies) ??
        semCsrf(request) ??
        new HttpResponse(null, {
          status: 204,
          headers: { "Set-Cookie": `${COOKIE}=; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=0` },
        })
      );
    }),

    http.get("*/v1/conversas", ({ request, cookies }) => {
      const negado = semSessao(cookies);
      if (negado) return negado;
      const busca = new URL(request.url).searchParams;
      const arquivadas = busca.get("arquivadas") === "true";
      const q = (busca.get("q") ?? "").trim().toLowerCase();
      const limite = Number(busca.get("limite") ?? 20);
      if (!Number.isInteger(limite) || limite < 1 || limite > 100) {
        return erro(422, "validation_error", "Requisição inválida.");
      }
      const cursor = busca.get("cursor");
      if (cursor !== null && !/^\d+$/.test(cursor)) return erro(422, "cursor_invalido", "Cursor inválido.");
      const inicio = Number(cursor ?? 0);
      const todas = conversasDeExemplo(agora()).filter(
        (c) => c.arquivada === arquivadas && (!q || c.titulo.toLowerCase().includes(q)),
      );
      const fim = inicio + limite;
      return HttpResponse.json({
        itens: todas.slice(inicio, fim),
        proximo_cursor: fim < todas.length ? String(fim) : null,
      });
    }),

    http.get("*/v1/conversas/:id", ({ params, cookies }) => {
      const negado = semSessao(cookies);
      if (negado) return negado;
      const conversa = conversaDeExemplo(String(params.id), agora());
      return conversa
        ? HttpResponse.json(conversa)
        : erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
    }),
  ];
}
