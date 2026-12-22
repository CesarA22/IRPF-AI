import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { COOKIE_DE_SESSAO, rotaPublica } from "@/server/sessao";

/**
 * Sem cookie de sessão, as telas do app levam ao login antes de renderizar qualquer coisa.
 * É só um atalho de navegação: quem valida a sessão é a API, em toda requisição. Por isso
 * o cookie vencido não é tratado aqui (a API responde 401 e a tela leva ao login).
 */
export function proxy(request: NextRequest) {
  if (rotaPublica(request.nextUrl.pathname) || request.cookies.has(COOKIE_DE_SESSAO)) {
    return NextResponse.next();
  }
  return NextResponse.redirect(new URL("/login", request.url));
}

export const config = {
  // O matcher só tira o que nunca é tela: a API (que tem a própria autenticação) e os arquivos do
  // Next. Quais telas abrem sem sessão é decidido em `rotaPublica`, que tem teste.
  matcher: ["/((?!api/|_next/).*)"],
};
