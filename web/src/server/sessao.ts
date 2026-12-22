/**
 * O que o servidor do web sabe sobre a sessão. É pouco, de propósito: quem cria, valida e encerra
 * a sessão é a API. Aqui ficam só o nome do cookie e as regras para repassá-lo sem levar junto o
 * que não é dele.
 */

/** Cookie de sessão emitido pela API (httpOnly: o JavaScript da página não o lê). */
export const COOKIE_DE_SESSAO = "irpf_sessao";

/** O par `irpf_sessao=valor` como veio no header `Cookie`, sem decodificar nem recodificar o valor. */
export function cookieDeSessao(cookie: string | null): string | null {
  const par = (cookie ?? "")
    .split(";")
    .map((parte) => parte.trim())
    .find((parte) => parte.startsWith(`${COOKIE_DE_SESSAO}=`));
  return par && par.length > COOKIE_DE_SESSAO.length + 1 ? par : null;
}

/** Diz se um header `Set-Cookie` é do cookie de sessão (inclusive o que o apaga, na saída). */
export function ehCookieDeSessao(setCookie: string): boolean {
  const igual = setCookie.indexOf("=");
  return igual > 0 && setCookie.slice(0, igual).trim() === COOKIE_DE_SESSAO;
}

const ROTAS_PUBLICAS = [/^\/login$/, /^\/c\/[^/]+$/, /^\/icon\.svg$/, /^\/healthz$/];

/**
 * Telas e arquivos que abrem sem cookie de sessão: o login, a página compartilhada, o ícone e a
 * verificação de saúde da hospedagem.
 */
export function rotaPublica(caminho: string): boolean {
  return ROTAS_PUBLICAS.some((rota) => rota.test(caminho));
}
