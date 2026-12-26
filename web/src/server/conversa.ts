import "server-only";
import { headers } from "next/headers";
import type { Conversa } from "@/lib/api/tipos";
import { levarIpDoCliente } from "./ip-do-cliente";
import { cookieDeSessao } from "./sessao";

const ID_VALIDO = /^[0-9a-f]{32}$/;
/** A página não espera a API além disto: passa do prazo, o navegador busca por conta própria. */
const PRAZO_MS = 5_000;

interface Dependencias {
  apiUrl: string | undefined;
  /** Headers da requisição da página. */
  pedido: Pick<Headers, "get">;
  fetch?: typeof fetch;
}

/**
 * Lê a conversa na API durante a renderização da página, com a sessão de quem pediu. Assim o
 * conteúdo já vai no HTML, sem esperar o JavaScript carregar para então buscar.
 *
 * - `Conversa`: vai pronta para a tela.
 * - `"sem_sessao"`: não há cookie, ou a API não o aceita mais. A página leva ao login.
 * - `null`: qualquer outra coisa (não encontrada, API fora, prazo). A tela busca de novo no
 *   navegador e mostra o estado certo: o caminho de erro continua sendo um só.
 */
export async function lerConversa(
  id: string,
  { apiUrl, pedido, fetch: buscar = fetch }: Dependencias,
): Promise<Conversa | "sem_sessao" | null> {
  const sessao = cookieDeSessao(pedido.get("cookie"));
  if (sessao === null) return "sem_sessao";
  if (!apiUrl || !ID_VALIDO.test(id)) return null;

  const cabecalhos = new Headers({ accept: "application/json", cookie: sessao });
  levarIpDoCliente(pedido, cabecalhos);

  try {
    const resposta = await buscar(`${apiUrl}/v1/conversas/${id}`, {
      headers: cabecalhos,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(PRAZO_MS),
    });
    if (resposta.status === 401) return "sem_sessao";
    if (!resposta.ok) return null;
    return (await resposta.json()) as Conversa;
  } catch {
    return null;
  }
}

/** A mesma leitura, com os headers da requisição atual. Só vale durante a renderização no servidor. */
export async function lerConversaDaPagina(id: string): Promise<Conversa | "sem_sessao" | null> {
  return lerConversa(id, { apiUrl: process.env.API_INTERNAL_URL, pedido: await headers() });
}
