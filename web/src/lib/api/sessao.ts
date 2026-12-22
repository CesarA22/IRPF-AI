"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, definirCsrf, irParaLogin, lerSessao, sessaoExpirou } from "./cliente";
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

/**
 * Encerra a sessão. Só vai ao login quando a API confirma a saída, ou quando responde que a sessão
 * já não existe (401). Em falha de rede ou erro do servidor a sessão pode continuar valendo: a
 * mutação termina em erro e quem chamou avisa e oferece nova tentativa.
 */
export function useSair() {
  const queryClient = useQueryClient();
  const concluir = () => {
    definirCsrf(null);
    queryClient.clear();
    irParaLogin();
  };
  return useMutation({
    mutationFn: async () => {
      try {
        await api<void>("/v1/sessao", { method: "DELETE" });
      } catch (erro) {
        if (!sessaoExpirou(erro)) throw erro;
      }
    },
    onSuccess: concluir,
  });
}
