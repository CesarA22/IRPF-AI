"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { aplicarEdicao, reler } from "@/lib/chat/cache";
import { api, irParaLogin, sessaoExpirou } from "./cliente";
import type { ConversaResumo } from "./tipos";

/** Sem resposta neste tempo, a tela diz que não sabe se deu certo. */
const PRAZO_MS = 15_000;

/**
 * Dá outro nome à conversa. A tela só muda com a resposta, e o nome que vale é o dela: a API tira o
 * CPF que houver nele. Um pedido sem resposta pode ter sido gravado: a releitura diz como ficou.
 */
export function useRenomear(id: string) {
  const cliente = useQueryClient();
  return useMutation({
    // Sem rede, falha na hora. O padrão guardaria o pedido e o enviaria quando a rede voltasse.
    networkMode: "always",
    mutationFn: (titulo: string) =>
      api<ConversaResumo>(`/v1/conversas/${encodeURIComponent(id)}`, {
        method: "PATCH",
        corpo: { titulo },
        signal: AbortSignal.timeout(PRAZO_MS),
      }),
    onSuccess: (conversa) => aplicarEdicao(cliente, conversa),
    onError: (erro) => {
      if (sessaoExpirou(erro)) irParaLogin();
      else reler(cliente, id);
    },
  });
}
