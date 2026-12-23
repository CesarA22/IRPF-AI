/**
 * O que um turno muda no cache do TanStack Query, sem esperar a API.
 *
 * As leituras continuam sendo a verdade: quando o turno termina, a lista e a conversa são
 * invalidadas e relidas. O que está aqui só evita que a tela fique parada até lá.
 */
import type { InfiniteData, QueryClient, QueryKey } from "@tanstack/react-query";
import { chaves } from "@/lib/api/conversas";
import type { Conversa, ConversaResumo, PaginaConversas } from "@/lib/api/tipos";
import { mensagensDoTurno, type Turno } from "./turno";

type Listas = InfiniteData<PaginaConversas, string | null>;

/** Todas as listas de conversas: ativas e arquivadas. */
const LISTAS = { queryKey: ["conversas"] } as const;

/** O que as listas tinham antes de uma mudança otimista. */
export type FotoDasListas = [QueryKey, Listas | undefined][];

function comItens(
  lista: Listas,
  trocar: (itens: ConversaResumo[], pagina: number) => ConversaResumo[],
): Listas {
  return { ...lista, pages: lista.pages.map((pagina, n) => ({ ...pagina, itens: trocar(pagina.itens, n) })) };
}

/**
 * Turno novo em uma conversa que já existe: ela sobe ao topo da lista em que está, com a data
 * nova (é o que a API faz ao abrir o turno). Devolve a foto das listas, para `restaurarListas`
 * desfazer se a API recusar o pedido.
 */
export async function subirNaLista(
  queryClient: QueryClient,
  conversaId: string,
  agora: string,
): Promise<FotoDasListas> {
  // Uma leitura em curso traria a ordem antiga e sobrescreveria a mudança. A lista que ainda está
  // na primeira carga segue: cancelada, ficaria sem dados até o fim do turno.
  await queryClient.cancelQueries({ ...LISTAS, predicate: (query) => query.state.data !== undefined });
  const foto = queryClient.getQueriesData<Listas>(LISTAS);
  queryClient.setQueriesData<Listas>(LISTAS, (lista) => {
    const conversa = lista?.pages.flatMap((pagina) => pagina.itens).find((c) => c.id === conversaId);
    if (!lista || !conversa) return lista;
    const noTopo = { ...conversa, atualizada_em: agora };
    return comItens(lista, (itens, pagina) => {
      const resto = itens.filter((c) => c.id !== conversaId);
      return pagina === 0 ? [noTopo, ...resto] : resto;
    });
  });
  return foto;
}

export function restaurarListas(queryClient: QueryClient, foto: FotoDasListas): void {
  for (const [chave, lista] of foto) queryClient.setQueryData(chave, lista);
}

/** Conversa que acabou de nascer: entra no topo das ativas, se a lista já estiver carregada. */
export function inserirNaLista(queryClient: QueryClient, conversa: ConversaResumo): void {
  queryClient.setQueryData<Listas>(chaves.lista(false), (lista) => {
    if (!lista || lista.pages.some((pagina) => pagina.itens.some((c) => c.id === conversa.id))) return lista;
    return comItens(lista, (itens, pagina) => (pagina === 0 ? [conversa, ...itens] : itens));
  });
}

/**
 * O título que chegou pelo evento `title`: vale na lista e na conversa aberta. O título que a
 * pessoa deu (`manual`) nunca é trocado, mesmo que um evento atrasado chegue depois dele.
 */
export function aplicarTitulo(
  queryClient: QueryClient,
  conversaId: string,
  titulo: string,
  provisorio: boolean,
): void {
  const mudanca = { titulo, titulo_origem: provisorio ? ("provisorio" as const) : ("automatico" as const) };
  queryClient.setQueriesData<Listas>(LISTAS, (lista) => {
    const troca = (c: ConversaResumo) => c.id === conversaId && c.titulo_origem !== "manual";
    if (!lista?.pages.some((pagina) => pagina.itens.some(troca))) return lista;
    return comItens(lista, (itens) => itens.map((c) => (troca(c) ? { ...c, ...mudanca } : c)));
  });
  queryClient.setQueryData<Conversa>(chaves.conversa(conversaId), (conversa) =>
    conversa && conversa.titulo_origem !== "manual" ? { ...conversa, ...mudanca } : conversa,
  );
}

/**
 * Põe o turno respondido na conversa do cache, no lugar do que ela já tinha do mesmo `turno_id`.
 * Para uma conversa nova, cria a entrada. Devolve false quando não havia onde gravar (conversa
 * antiga que não está no cache): aí só a releitura mostra o turno.
 */
export function gravarTurno(queryClient: QueryClient, turno: Turno, { nova = false } = {}): boolean {
  const { conversaId } = turno;
  if (conversaId === null || turno.fase !== "respondida") return false;
  const doTurno = mensagensDoTurno(turno);
  const atual = queryClient.getQueryData<Conversa>(chaves.conversa(conversaId));
  if (!atual && !nova) return false;
  const base: Conversa = atual ?? {
    id: conversaId,
    titulo: turno.titulo?.texto ?? "Nova conversa",
    titulo_origem: turno.titulo && !turno.titulo.provisorio ? "automatico" : "provisorio",
    arquivada: false,
    compartilhada: false,
    criada_em: turno.inicio,
    atualizada_em: turno.inicio,
    mensagens: [],
    compartilhamento: null,
  };
  queryClient.setQueryData<Conversa>(chaves.conversa(conversaId), {
    ...base,
    atualizada_em: turno.inicio,
    mensagens: [...base.mensagens.filter((m) => m.turno_id !== turno.turnoId), ...doTurno],
  });
  return true;
}
