"use client";

import {
  useInfiniteQuery,
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
  type QueryKey,
} from "@tanstack/react-query";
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

/**
 * "Mostrar mais antigas" de uma lista. As tentativas ficam no cache, e não em quem pediu: a barra fixa e a
 * gaveta mostram a mesma lista, e o que uma sabe a outra também sabe. `falhou` vale para a última tentativa
 * que terminou, e só outra muda isso: a releitura da lista não traz a página que falta.
 */
export function useMaisAntigas(lista: QueryKey, { fetchNextPage }: ReturnType<typeof useConversas>) {
  const cliente = useQueryClient();
  const daLista = { mutationKey: ["mais-antigas", ...lista], exact: true };
  const { mutateAsync } = useMutation({
    mutationKey: daLista.mutationKey,
    // A que deu certo também fica: sem ela, a que falhou antes voltaria a ser a última.
    gcTime: Infinity,
    mutationFn: async () => void (await fetchNextPage({ throwOnError: true })),
  });
  const tentativas = useMutationState({ filters: daLista, select: ({ state }) => state.status });
  return {
    /** Uma de cada vez: o segundo clique, que chega antes de a tela mudar, não é outra tentativa. */
    pedir: async () => {
      if (cliente.isMutating(daLista) === 0) await mutateAsync();
    },
    pedindo: tentativas.includes("pending"),
    falhou: tentativas.findLast((estado) => estado !== "pending") === "error",
  };
}

/** `inicial`: a conversa que já veio pronta do servidor com a página, quando veio. */
export function useConversa(id: string, inicial?: Conversa | null) {
  return useQuery({
    queryKey: chaves.conversa(id),
    initialData: inicial ?? undefined,
    queryFn: ({ signal }) => api<Conversa>(`/v1/conversas/${encodeURIComponent(id)}`, { signal }),
  });
}
