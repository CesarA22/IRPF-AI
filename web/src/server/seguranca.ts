/**
 * Cabeçalhos de segurança do web.
 *
 * A política de conteúdo muda a cada requisição, por causa do nonce, e sai do `proxy.ts`. Os
 * outros cabeçalhos são fixos e saem do `next.config.ts`, em toda resposta.
 */

/** Valor de uso único que autoriza os scripts e estilos desta resposta: 128 bits aleatórios. */
export function gerarNonce(): string {
  return Buffer.from(crypto.getRandomValues(new Uint8Array(16))).toString("base64");
}

/**
 * Política de conteúdo das páginas. Script e folha de estilo só rodam com o nonce da requisição:
 * o que alguém conseguir injetar no HTML não executa. Tudo o mais vem só do próprio domínio, e a
 * página não pode ser embutida em frame de ninguém.
 *
 * `'strict-dynamic'` deixa os scripts que o Next carrega (os pedaços da página) herdarem a
 * confiança do script com nonce que os pediu.
 */
export function politicaDeConteudo(nonce: string, { desenvolvimento }: { desenvolvimento: boolean }): string {
  return [
    "default-src 'self'",
    // No servidor de desenvolvimento o React usa `eval` para reconstruir erros, e o Next injeta
    // estilo sem nonce na recarga a quente. Em produção, nenhum dos dois.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${desenvolvimento ? " 'unsafe-eval'" : ""}`,
    desenvolvimento ? "style-src 'self' 'unsafe-inline'" : `style-src 'self' 'nonce-${nonce}'`,
    "img-src 'self'",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "frame-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

/** Resposta do repasse `/api`: é dado, não página. Não carrega nada e não entra em frame. */
export const POLITICA_DA_API = "default-src 'none'; frame-ancestors 'none'";

/**
 * Cabeçalhos iguais em toda resposta.
 *
 * - `Strict-Transport-Security`: dois anos, sem `includeSubDomains`. O domínio do web pode vir a
 *   ser um domínio do escritório, e os subdomínios dele não são nossos para obrigar a HTTPS.
 * - `Permissions-Policy`: o app não usa nenhum recurso do aparelho.
 * - `X-Robots-Tag`: ferramenta interna, e o link público é para quem o recebeu. Nada é para
 *   buscador: nem página, nem repasse da API, nem arquivo.
 */
export const CABECALHOS_FIXOS: { key: string; value: string }[] = [
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Strict-Transport-Security", value: "max-age=63072000" },
  { key: "X-Robots-Tag", value: "noindex, nofollow" },
  {
    key: "Permissions-Policy",
    value: [
      "accelerometer",
      "browsing-topics",
      "camera",
      "display-capture",
      "geolocation",
      "gyroscope",
      "magnetometer",
      "microphone",
      "payment",
      "usb",
    ]
      .map((recurso) => `${recurso}=()`)
      .join(", "),
  },
];

/**
 * Só na página do link público (`/c/<token>`), por cima dos fixos.
 *
 * - `Referrer-Policy`: o endereço carrega o token, que é a chave de leitura. A página não informa
 *   a origem a ninguém, nem mesmo ao link externo que uma resposta traga.
 * - `Cache-Control`: nenhum cache guarda a página. O link revogado para de abrir na hora.
 */
export const CABECALHOS_DO_LINK_PUBLICO: { key: string; value: string }[] = [
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "Cache-Control", value: "no-store" },
];
