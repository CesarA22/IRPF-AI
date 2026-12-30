"use client";

import { CancelledError, useInfiniteQuery, useQuery, type QueryKey } from "@tanstack/react-query";
import { api } from "./cliente";
import { usePodePedir } from "./sessao";
import { useTentativas } from "./tentativas";
import type { Conversa, PaginaConversas } from "./tipos";

export const chaves = {
  lista: (arquivadas: boolean) => ["conversas", { arquivadas }] as const,
  conversa: (id: string) => ["conversa", id] as const,
};

const LIMITE = 30;

export function useConversas({ arquivadas = false }: { arquivadas?: boolean } = {}) {
  return useInfiniteQuery({
    queryKey: chaves.lista(arquivadas),
    enabled: usePodePedir(),
    queryFn: ({ pageParam, signal }) => {
      const busca = new URLSearchParams({ arquivadas: String(arquivadas), limite: String(LIMITE) });
      if (pageParam) busca.set("cursor", pageParam);
      return api<PaginaConversas>(`/v1/conversas?${busca}`, { signal });
    },
    initialPageParam: null as string | null,
    getNextPageParam: (pagina) => pagina.proximo_cursor,
  });
}

/** "Mostrar mais antigas" de uma lista. A releitura dela não traz a página que falta: só outra tentativa. */
export function useMaisAntigas(
  lista: QueryKey,
  { data, fetchNextPage }: ReturnType<typeof useConversas>,
  aoFalhar: () => void,
) {
  // Só a conta: a tentativa fica no cache, e guardaria com ela a lista deste momento.
  const paginas = data?.pages.length;
  return useTentativas(
    ["mais-antigas", ...lista],
    async () => {
      const { data: depois } = await fetchNextPage({ throwOnError: true });
      // A pergunta enviada cancela as leituras da lista, e esta termina sem erro e sem a página.
      if (depois?.pages.length === paginas) throw new CancelledError();
    },
    aoFalhar,
  );
}

/**
 * `inicial`: a conversa que já veio pronta do servidor com a página, quando veio. `excluida`: não há o
 * que ler, e o que já foi lido espera o desfazer.
 */
export function useConversa(id: string, inicial?: Conversa | null, { excluida = false } = {}) {
  const podePedir = usePodePedir();
  return useQuery({
    queryKey: chaves.conversa(id),
    enabled: podePedir && !excluida,
    initialData: inicial ?? undefined,
    queryFn: ({ signal }) => api<Conversa>(`/v1/conversas/${encodeURIComponent(id)}`, { signal }),
  });
}
