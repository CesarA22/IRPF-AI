import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/** Nome do cookie de sessão emitido pela API (httpOnly: o JavaScript da página não o lê). */
const COOKIE_DE_SESSAO = "irpf_sessao";

/**
 * Sem cookie de sessão, as telas do app levam ao login antes de renderizar qualquer coisa.
 * É só um atalho de navegação: quem valida a sessão é a API, em toda requisição. Por isso
 * o cookie vencido não é tratado aqui (a API responde 401 e a tela leva ao login).
 */
export function proxy(request: NextRequest) {
  if (request.cookies.has(COOKIE_DE_SESSAO)) return NextResponse.next();
  return NextResponse.redirect(new URL("/login", request.url));
}

export const config = {
  // Fora: a API (tem a sua própria autenticação), o login, a página pública /c/<token>,
  // os arquivos do Next e qualquer arquivo com extensão.
  matcher: ["/((?!api/|login|c/|_next/|.*\\.[\\w]+$).*)"],
};
