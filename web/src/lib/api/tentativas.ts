"use client";

import {
  isCancelledError,
  useMutation,
  useMutationState,
  useQueryClient,
  type MutationKey,
} from "@tanstack/react-query";

/**
 * O que a pessoa pede por um botão que está em mais de um lugar: a barra fixa e a gaveta são duas vistas do
 * mesmo. As tentativas ficam no cache, e não em quem pediu, e o que uma vista sabe a outra também sabe.
 *
 * - Uma de cada vez. O segundo clique, que chega antes de a tela mudar, não é outra tentativa.
 * - `aoFalhar` é chamado uma vez por tentativa que falhou, mesmo que quem pediu já tenha saído da página.
 * - `falhou` vale para a última que terminou, e só outra muda isso. A cancelada (`CancelledError`) não
 *   conta: nem deu certo, nem falhou.
 */
export function useTentativas(chave: MutationKey, pedido: () => Promise<void>, aoFalhar: () => void) {
  const cliente = useQueryClient();
  const daqui = { mutationKey: chave, exact: true };
  const { mutate } = useMutation({
    mutationKey: chave,
    mutationFn: pedido,
    onError: (erro) => {
      if (!isCancelledError(erro)) aoFalhar();
    },
    // A que deu certo também fica: sem ela, a que falhou antes voltaria a ser a última.
    gcTime: Infinity,
  });
  const estados = useMutationState({
    filters: daqui,
    select: ({ state }) => (isCancelledError(state.error) ? "cancelada" : state.status),
  });
  return {
    pedir: () => {
      // No cache, e não no que a tela mostra: ela só fica sabendo do primeiro clique depois do segundo.
      if (cliente.isMutating(daqui) === 0) mutate();
    },
    pedindo: estados.includes("pending"),
    falhou: estados.findLast((estado) => estado === "success" || estado === "error") === "error",
  };
}
