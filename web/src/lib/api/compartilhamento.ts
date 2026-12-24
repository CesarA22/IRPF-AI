"use client";

import { useMutation, useQueryClient, type InfiniteData, type QueryClient } from "@tanstack/react-query";
import { api, irParaLogin, sessaoExpirou } from "./cliente";
import { chaves } from "./conversas";
import type { Conversa, LinkPublico, PaginaConversas } from "./tipos";

/** O formato do token: 32 bytes em base64 de URL. É o mesmo que a página pública aceita. */
const TOKEN = /^[A-Za-z0-9_-]{43}$/;

/**
 * O endereço que abre o link público. Só a origem do próprio app e o token: nada da conta, da
 * conversa ou de quem compartilhou vai nele.
 */
export function enderecoPublico(token: string, origem: string): string {
  return `${origem}/c/${token}`;
}

const caminho = (id: string) => `/v1/conversas/${encodeURIComponent(id)}/compartilhar`;

/** Leva o link (ou a falta dele) à conversa aberta e à lista, sem esperar uma releitura. */
function gravar(cliente: QueryClient, id: string, link: LinkPublico | null): void {
  cliente.setQueryData<Conversa>(
    chaves.conversa(id),
    (atual) => atual && { ...atual, compartilhada: link !== null, compartilhamento: link },
  );
  cliente.setQueriesData<InfiniteData<PaginaConversas>>(
    { queryKey: ["conversas"] },
    (atual) =>
      atual && {
        ...atual,
        pages: atual.pages.map((pagina) => ({
          ...pagina,
          itens: pagina.itens.map((item) =>
            item.id === id ? { ...item, compartilhada: link !== null } : item,
          ),
        })),
      },
  );
  // Uma leitura da conversa que já estava a caminho traria o estado de antes: ela é cancelada,
  // e a conversa é lida de novo.
  void cliente.invalidateQueries({ queryKey: chaves.conversa(id) });
}

/** Sessão que caiu no meio: a tela de login é o único caminho, como nas leituras. */
function aoFalhar(erro: unknown): void {
  if (sessaoExpirou(erro)) irParaLogin();
}

/**
 * Cria o link público da conversa. Com um link já ativo, a API devolve o mesmo. Nada muda na
 * tela antes da resposta: o link só aparece quando existe de verdade.
 */
export function useCompartilhar(id: string) {
  const cliente = useQueryClient();
  return useMutation({
    mutationFn: async (): Promise<LinkPublico> => {
      const link = await api<LinkPublico | undefined>(caminho(id), { method: "POST" });
      // O token vira endereço na tela: fora do formato, é falha, e não um link que não abre.
      if (
        typeof link?.token !== "string" ||
        !TOKEN.test(link.token) ||
        Number.isNaN(Date.parse(link.criado_em))
      ) {
        throw new Error("Resposta fora do contrato ao criar o link público.");
      }
      return { token: link.token, criado_em: link.criado_em };
    },
    onSuccess: (link) => gravar(cliente, id, link),
    onError: aoFalhar,
  });
}

/**
 * Revoga o link: a página pública passa a responder 404 na hora. Nada muda na tela antes da
 * resposta, porque dizer "revogado" com o link ainda no ar seria o pior erro possível aqui.
 */
export function useRevogarLink(id: string) {
  const cliente = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>(caminho(id), { method: "DELETE" }),
    onSuccess: () => gravar(cliente, id, null),
    onError: aoFalhar,
  });
}
