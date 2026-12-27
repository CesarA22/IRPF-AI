"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, definirCsrf, irParaLogin, lerSessao, sessaoExpirou } from "./cliente";
import { useTentativas } from "./tentativas";
import type { LoginRequest, Sessao, TrocaDeSenha } from "./tipos";

export const CHAVE_SESSAO = ["sessao"] as const;
/** Neste navegador, a sessão espera a troca da senha. Só para a página que recarrega saber antes de perguntar. */
const ANOTACAO = "irpf:trocar-senha";
const TROCA = "trocar-senha";
/** Sem resposta neste tempo, a tela diz que não sabe se a senha foi trocada. */
const PRAZO_DA_TROCA_MS = 15_000;

/** Sessão atual. Também é o que entrega o token de CSRF depois de recarregar a página. */
export function useSessao() {
  return useQuery({
    queryKey: CHAVE_SESSAO,
    queryFn: ({ signal }) => lerSessao(signal),
    staleTime: 5 * 60_000,
  });
}

function anotarTroca(obrigatoria: boolean): void {
  try {
    if (obrigatoria) window.localStorage.setItem(ANOTACAO, "sim");
    else window.localStorage.removeItem(ANOTACAO);
  } catch {
    // Storage bloqueado: ao recarregar, a API recusa o que a página pedir antes de ler a sessão.
  }
}

function trocaAnotada(): boolean {
  try {
    return window.localStorage.getItem(ANOTACAO) !== null;
  } catch {
    return false;
  }
}

/** Com a senha temporária, a API recusa tudo o que não é trocá-la ou sair: nada é pedido até a troca. */
export function usePodePedir(): boolean {
  const { data, isPending } = useSessao();
  const [esperar] = useState(trocaAnotada);
  return data ? !data.troca_de_senha_obrigatoria : !(esperar && isPending);
}

/** O pedido que abre uma sessão. Ela substitui a que a aba tinha. */
function useAbrirSessao<Corpo>(chave: string, abrir: (corpo: Corpo) => Promise<Sessao>) {
  const queryClient = useQueryClient();
  const daqui = { mutationKey: [chave] };
  const { mutate, ...estado } = useMutation({
    ...daqui,
    mutationFn: (pedido: () => Promise<Sessao>) => pedido(),
    onSuccess: (sessao) => {
      definirCsrf(sessao.csrf_token);
      anotarTroca(sessao.troca_de_senha_obrigatoria);
      queryClient.setQueryData(CHAVE_SESSAO, sessao);
    },
    // O pedido leva a senha: ele não fica na memória depois que a tela sai.
    gcTime: 0,
  });
  const pedir = (corpo: Corpo, onSuccess?: (sessao: Sessao) => void) => {
    // No cache, e não no que a tela mostra: ela só fica sabendo do primeiro clique depois do segundo.
    if (queryClient.isMutating(daqui) === 0) mutate(() => abrir(corpo), { onSuccess });
  };
  return { ...estado, pedir };
}

export const useEntrar = () =>
  useAbrirSessao("entrar", (corpo: LoginRequest) => api<Sessao>("/v1/sessao", { method: "POST", corpo }));

/** Se há uma troca de senha no ar, no momento em que se pergunta. */
export function useTrocandoSenha(): () => boolean {
  const queryClient = useQueryClient();
  return () => queryClient.isMutating({ mutationKey: [TROCA] }) > 0;
}

/** Troca a senha pela que a pessoa escolheu. Todas as sessões da conta terminam, e esta é outra. */
export const useTrocarSenha = () =>
  useAbrirSessao(TROCA, (corpo: TrocaDeSenha) => {
    const signal = AbortSignal.timeout(PRAZO_DA_TROCA_MS);
    return api<Sessao>("/v1/sessao/senha", { method: "POST", corpo, signal });
  });

/**
 * Encerra a sessão. Só vai ao login quando a API confirma a saída, ou quando responde que a sessão
 * já não existe (401). Em falha de rede ou erro do servidor a sessão pode continuar valendo: quem chamou
 * avisa (`aoFalhar`) e oferece nova tentativa. `onde`: a falha só aparece onde a pessoa pediu.
 */
export function useSair(aoFalhar: () => void, onde: "conta" | "troca" = "conta") {
  const queryClient = useQueryClient();
  return useTentativas(
    ["sair", onde],
    async () => {
      try {
        await api<void>("/v1/sessao", { method: "DELETE" });
      } catch (erro) {
        if (!sessaoExpirou(erro)) throw erro;
      }
      definirCsrf(null);
      queryClient.clear();
      irParaLogin();
    },
    aoFalhar,
  );
}
