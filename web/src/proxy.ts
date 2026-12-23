import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { gerarNonce, politicaDeConteudo } from "@/server/seguranca";
import { COOKIE_DE_SESSAO, rotaPublica } from "@/server/sessao";

/**
 * Roda antes de toda tela. Faz duas coisas:
 *
 * 1. Sem cookie de sessão, leva ao login antes de renderizar qualquer coisa. É só um atalho de
 *    navegação: quem valida a sessão é a API, em toda requisição. Por isso o cookie vencido não é
 *    tratado aqui (a API responde 401 e a tela leva ao login).
 * 2. Gera o nonce da requisição e a política de conteúdo. A política vai na resposta, para o
 *    navegador, e na requisição, de onde o Next tira o nonce para marcar os próprios scripts.
 */
export function proxy(request: NextRequest) {
  const nonce = gerarNonce();
  const politica = politicaDeConteudo(nonce, { desenvolvimento: process.env.NODE_ENV === "development" });

  let resposta: NextResponse;
  if (rotaPublica(request.nextUrl.pathname) || request.cookies.has(COOKIE_DE_SESSAO)) {
    // `set` sobrescreve: um `x-nonce` mandado pelo cliente nunca chega à renderização.
    const headers = new Headers(request.headers);
    headers.set("x-nonce", nonce);
    headers.set("content-security-policy", politica);
    resposta = NextResponse.next({ request: { headers } });
  } else {
    resposta = NextResponse.redirect(new URL("/login", request.url));
  }
  resposta.headers.set("content-security-policy", politica);
  return resposta;
}

export const config = {
  // O matcher só tira o que nunca é tela: a API (que tem a própria autenticação) e os arquivos do
  // Next. Quais telas abrem sem sessão é decidido em `rotaPublica`, que tem teste.
  matcher: ["/((?!api/|_next/).*)"],
};
