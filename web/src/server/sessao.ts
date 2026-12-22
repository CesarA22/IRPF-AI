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

const ROTAS_PUBLICAS = [/^\/login$/, /^\/c\/[^/]+$/, /^\/icon\.svg$/];

/** Telas e arquivos que abrem sem cookie de sessão: o login, a página compartilhada e o ícone. */
export function rotaPublica(caminho: string): boolean {
  return ROTAS_PUBLICAS.some((rota) => rota.test(caminho));
}

/**
 * Quantos proxies confiáveis há na frente do web (variável `TRUSTED_PROXY_HOPS`, padrão 1: a borda
 * da hospedagem). É o que diz qual IP do `X-Forwarded-For` é o do cliente. Valor inválido vale 1.
 */
export function saltosConfiaveis(valor: string | undefined): number {
  const saltos = Number(valor);
  return Number.isInteger(saltos) && saltos >= 1 ? saltos : 1;
}

const cadeiasVistas = new Set<number>();

/** Só para os testes: zera a memória dos avisos já dados. */
export function esquecerCadeiasVistas(): void {
  cadeiasVistas.clear();
}

/**
 * Registra, sem IP nenhum, quando o `X-Forwarded-For` chega com um número de valores diferente
 * do de saltos confiáveis. É como se confere `TRUSTED_PROXY_HOPS` no primeiro deploy: uma
 * requisição comum, sem o header, chega com um valor por proxy. Um aviso por tamanho, no máximo
 * cinco por processo, porque cliente atrás de proxy próprio também manda cadeia mais longa.
 */
export function conferirCadeia(xForwardedFor: string | null, saltos: number): void {
  const tamanho = (xForwardedFor ?? "").split(",").filter((parte) => parte.trim()).length;
  if (tamanho === 0 || tamanho === saltos || cadeiasVistas.has(tamanho) || cadeiasVistas.size >= 5) return;
  cadeiasVistas.add(tamanho);
  console.warn(
    `proxy_api: X-Forwarded-For chegou com ${tamanho} ${tamanho === 1 ? "valor" : "valores"} e TRUSTED_PROXY_HOPS é ${saltos}`,
  );
}

/**
 * IP do cliente: o que o proxy confiável mais distante acrescentou ao `X-Forwarded-For`, contando
 * da direita. O que vem antes dele foi escrito por quem fez a requisição e não vale. Se a cadeia é
 * mais curta que o número de saltos, não há IP confiável.
 */
export function ipDoCliente(xForwardedFor: string | null, saltos = 1): string | null {
  const cadeia = (xForwardedFor ?? "")
    .split(",")
    .map((parte) => parte.trim())
    .filter(Boolean);
  return cadeia.at(-saltos) ?? null;
}
