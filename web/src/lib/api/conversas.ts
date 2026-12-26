"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { api } from "./cliente";
import type { Conversa, PaginaConversas } from "./tipos";

export const chaves = {
  lista: (arquivadas: boolean) => ["conversas", { arquivadas }] as const,
  conversa: (id: string) => ["conversa", id] as const,
};

const LIMITE = 30;

export function useConversas({ arquivadas = false }: { arquivadas?: boolean } = {}) {
  return useInfiniteQuery({
    queryKey: chaves.lista(arquivadas),
    queryFn: ({ pageParam, signal }) => {
      const busca = new URLSearchParams({ arquivadas: String(arquivadas), limite: String(LIMITE) });
      if (pageParam) busca.set("cursor", pageParam);
      return api<PaginaConversas>(`/v1/conversas?${busca}`, { signal });
    },
    initialPageParam: null as string | null,
    getNextPageParam: (pagina) => pagina.proximo_cursor,
  });
}

/** `inicial`: a conversa que já veio pronta do servidor com a página, quando veio. */
export function useConversa(id: string, inicial?: Conversa | null) {
  return useQuery({
    queryKey: chaves.conversa(id),
    initialData: inicial ?? undefined,
    queryFn: ({ signal }) => api<Conversa>(`/v1/conversas/${encodeURIComponent(id)}`, { signal }),
  });
}
