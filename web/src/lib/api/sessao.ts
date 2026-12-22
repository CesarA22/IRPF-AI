"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, definirCsrf, irParaLogin, lerSessao } from "./cliente";
import type { Sessao } from "./tipos";

const CHAVE_SESSAO = ["sessao"] as const;

/** Sessão atual. Também é o que entrega o token de CSRF depois de recarregar a página. */
export function useSessao() {
  return useQuery({
    queryKey: CHAVE_SESSAO,
    queryFn: ({ signal }) => lerSessao(signal),
    staleTime: 5 * 60_000,
  });
}

export function useEntrar() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (credenciais: { usuario: string; senha: string }) =>
      api<Sessao>("/v1/sessao", { method: "POST", corpo: credenciais }),
    onSuccess: (sessao) => {
      definirCsrf(sessao.csrf_token);
      queryClient.setQueryData(CHAVE_SESSAO, sessao);
    },
  });
}

export function useSair() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>("/v1/sessao", { method: "DELETE" }),
    onSettled: () => {
      definirCsrf(null);
      queryClient.clear();
      irParaLogin();
    },
  });
}
