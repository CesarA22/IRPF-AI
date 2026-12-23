import "server-only";
import { headers } from "next/headers";
import { cache } from "react";
import type { CitacaoPublica, Compartilhado, MensagemPublica } from "@/lib/api/tipos";
import { semNumero } from "@/lib/publico/numeros";
import { levarIpDoCliente } from "./ip-do-cliente";

/** O token do link: 256 bits aleatórios em base64 de URL, 43 caracteres. */
const TOKEN_VALIDO = /^[A-Za-z0-9_-]{43}$/;
/** A página não espera a API além disto. */
const PRAZO_MS = 5_000;

/**
 * - `ok`: a conversa, já limpa para a tela.
 * - `nao_encontrado`: link inexistente, revogado, de conversa excluída ou com o token fora do
 *   formato. Um caso só, de propósito: a página não diz qual deles é.
 * - `indisponivel`: a API não respondeu como se espera (fora do ar, prazo, resposta estranha).
 */
export type LeituraDoCompartilhado =
  { estado: "ok"; conversa: Compartilhado } | { estado: "nao_encontrado" } | { estado: "indisponivel" };

interface Dependencias {
  apiUrl: string | undefined;
  /** Headers da requisição da página. */
  pedido: Pick<Headers, "get">;
  fetch?: typeof fetch;
}

const ehObjeto = (valor: unknown): valor is Record<string, unknown> =>
  typeof valor === "object" && valor !== null && !Array.isArray(valor);
const ehData = (valor: unknown): valor is string =>
  typeof valor === "string" && !Number.isNaN(Date.parse(valor));

function citacaoPublica(bruta: unknown): CitacaoPublica | null {
  if (!ehObjeto(bruta) || typeof bruta.ref !== "string" || typeof bruta.label !== "string") return null;
  return {
    ref: semNumero(bruta.ref),
    label: semNumero(bruta.label),
    texto: typeof bruta.texto === "string" ? semNumero(bruta.texto) : null,
    status: bruta.status === "aprovado" || bruta.status === "proposto" ? bruta.status : null,
  };
}

function mensagemPublica(bruta: unknown): MensagemPublica | null {
  if (!ehObjeto(bruta) || (bruta.papel !== "user" && bruta.papel !== "assistant")) return null;
  if (typeof bruta.conteudo !== "string" || !ehData(bruta.criada_em) || !Array.isArray(bruta.citacoes))
    return null;
  const citacoes = bruta.citacoes.map(citacaoPublica);
  if (citacoes.includes(null)) return null;
  return {
    papel: bruta.papel,
    // A pergunta é texto simples e sai conferida daqui. A resposta é markdown e fica como veio:
    // trocar um pedaço dela agora partiria um número que só se completa depois de interpretado.
    // Quem a confere é o `rehypeSemNumero`, de uma vez, na árvore de cada bloco.
    conteudo: bruta.papel === "user" ? semNumero(bruta.conteudo) : bruta.conteudo,
    resumida: bruta.resumida === true,
    criada_em: bruta.criada_em,
    citacoes: citacoes as CitacaoPublica[],
  };
}

/**
 * A resposta da API, campo a campo. Só passa o que é do contrato público: um campo a mais (custo,
 * consulta ao grafo, id interno) não chega à página nem ao HTML. Fora do contrato, null.
 *
 * O texto que a página mostra como veio (título, pergunta, fontes) passa por `semNumero`: a API já
 * o entrega sem CPF, CNPJ nem número longo, e se algum escapar (em claro ou como pseudônimo
 * `<cpf:…>`) ele sai aqui.
 *
 * **O markdown da resposta NÃO é conferido aqui, e por isso só pode existir no servidor.** Ele
 * sai deste módulo como a API mandou e só pode ser lido pelo `MarkdownPublico`, que o interpreta
 * e confere a árvore antes de gerar o HTML. Nunca o passe a um componente de cliente nem o use
 * como texto (título da página, descrição, resumo): o e2e do retrato hostil reprova se ele
 * aparecer no HTML.
 */
export function compartilhadoDe(bruto: unknown): Compartilhado | null {
  if (!ehObjeto(bruto) || typeof bruto.titulo !== "string" || !ehData(bruto.compartilhado_em)) return null;
  if (!Array.isArray(bruto.mensagens)) return null;
  const mensagens = bruto.mensagens.map(mensagemPublica);
  if (mensagens.includes(null)) return null;
  return {
    titulo: semNumero(bruto.titulo),
    compartilhado_em: bruto.compartilhado_em,
    mensagens: mensagens as MensagemPublica[],
  };
}

/**
 * Lê na API a conversa de um link público, durante a renderização da página.
 *
 * O pedido vai sem cookie: o link mostra o mesmo a quem tem e a quem não tem sessão, e nada da
 * conta de quem abre entra na página. O token vai no caminho do pedido; fora do formato, ele nem
 * sai daqui.
 */
export async function lerCompartilhado(
  token: string,
  { apiUrl, pedido, fetch: buscar = fetch }: Dependencias,
): Promise<LeituraDoCompartilhado> {
  if (!TOKEN_VALIDO.test(token)) return { estado: "nao_encontrado" };
  if (!apiUrl) return { estado: "indisponivel" };

  const cabecalhos = new Headers({ accept: "application/json" });
  levarIpDoCliente(pedido, cabecalhos);

  try {
    const resposta = await buscar(`${apiUrl}/v1/compartilhados/${token}`, {
      headers: cabecalhos,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(PRAZO_MS),
    });
    if (resposta.status === 404) return { estado: "nao_encontrado" };
    if (resposta.status !== 200) return { estado: "indisponivel" };
    const conversa = compartilhadoDe(await resposta.json());
    return conversa ? { estado: "ok", conversa } : { estado: "indisponivel" };
  } catch {
    return { estado: "indisponivel" };
  }
}

/**
 * A mesma leitura, com os headers da requisição atual. Uma por requisição: o título da aba e a
 * página usam o mesmo resultado.
 */
export const lerCompartilhadoDaPagina = cache(async (token: string): Promise<LeituraDoCompartilhado> =>
  lerCompartilhado(token, { apiUrl: process.env.API_INTERNAL_URL, pedido: await headers() }),
);
