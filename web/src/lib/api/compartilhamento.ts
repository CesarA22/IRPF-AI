"use client";

import {
  useMutation,
  useMutationState,
  useQueryClient,
  type InfiniteData,
  type Mutation,
  type MutationStatus,
  type QueryClient,
} from "@tanstack/react-query";
import { useCallback, useEffect } from "react";
import { api, irParaLogin, pedir, sessaoExpirou } from "./cliente";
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

/** Cria o link público da conversa. Com um link já ativo, a API devolve o mesmo. */
async function criarLink(id: string): Promise<LinkPublico> {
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
}

/** Revoga o link: a página pública passa a responder 404 na hora. Só o 204 confirma isso. */
async function revogarLink(id: string): Promise<void> {
  const resposta = await pedir(caminho(id), { method: "DELETE" });
  if (resposta.status !== 204) throw new Error("Resposta fora do contrato ao revogar o link público.");
}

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
  reler(cliente, id);
}

/**
 * Lê a conversa de novo. Uma leitura que já estava a caminho traria o estado de antes: ela é
 * cancelada. O que está na tela fica até a resposta chegar.
 */
function reler(cliente: QueryClient, id: string): void {
  void cliente.invalidateQueries({ queryKey: chaves.conversa(id) });
}

/** Um pedido de compartilhamento. É guardado com a operação e vale também com o diálogo fechado. */
class Pedido {
  /** A pessoa saiu antes de o pedido terminar: o link que nascer dele é revogado em seguida. */
  desistiu = false;
  /** O desfecho já estava na tela quando o diálogo fechou. */
  visto = false;
  constructor(readonly acao: "criar" | "revogar") {}
}

/** O pedido mais recente da conversa e em que pé ele está. */
export interface UltimoPedido {
  pedido: Pedido;
  estado: MutationStatus;
  erro: unknown;
}

const daConversa = (id: string) => ({ mutationKey: ["compartilhar", id], exact: true });

const pedidoDe = ({ state }: Mutation): UltimoPedido => ({
  pedido: state.variables as Pedido,
  estado: state.status,
  erro: state.error,
});

/**
 * Criar e revogar o link público de uma conversa, uma operação de cada vez.
 *
 * - **Nenhum pedido começa com outro em curso**, mesmo que o diálogo feche e abra de novo ou que a
 *   pessoa troque de conversa e volte: dois pedidos que se cruzam no caminho podem terminar na
 *   ordem trocada e deixar no ar um link que a tela diz não existir.
 * - **Nada muda na tela antes de a API responder.** O link só aparece quando existe, e só some
 *   quando foi revogado. Se o pedido falha, a conversa é lida de novo: a rede pode ter caído
 *   depois de a API fazer o que foi pedido.
 * - **Fechar o diálogo, ou sair da conversa, cancela a criação em curso.** Interromper o pedido no
 *   navegador não bastaria, porque a API pode já tê-lo recebido. Por isso a resposta é esperada, e
 *   o link que nasceu é revogado como parte da mesma operação. A revogação em curso não se cancela:
 *   sair não pode deixar no ar um link que a pessoa mandou tirar.
 */
export function useLinkPublico(id: string) {
  const cliente = useQueryClient();

  const { mutate } = useMutation({
    mutationKey: daConversa(id).mutationKey,
    // Sem rede, falha na hora. O padrão guardaria o pedido e o enviaria quando a rede voltasse.
    networkMode: "always",
    // O desfecho espera quem fechou o diálogo antes dele: uma revogação que falhou não se perde.
    gcTime: Infinity,
    mutationFn: async (pedido: Pedido) => {
      if (pedido.acao === "criar") {
        try {
          gravar(cliente, id, await criarLink(id));
        } catch (erro) {
          if (!pedido.desistiu) throw erro;
        }
        if (!pedido.desistiu) return;
      }
      await revogarLink(id);
      gravar(cliente, id, null);
    },
    onError: (erro) => {
      // Sessão que caiu no meio: a tela de login é o único caminho, como nas leituras.
      if (sessaoExpirou(erro)) irParaLogin();
      else reler(cliente, id);
    },
  });

  const ultimo = useMutationState({ filters: daConversa(id), select: pedidoDe }).at(-1) ?? null;

  function comecar(acao: Pedido["acao"]) {
    if (cliente.isMutating(daConversa(id)) === 0) mutate(new Pedido(acao));
  }

  /** Quem sai com um pedido em curso desiste dele. Só a criação muda com isso. */
  const desistir = useCallback(() => {
    const emCurso = cliente.getMutationCache().findAll({ ...daConversa(id), status: "pending" });
    for (const mutacao of emCurso) pedidoDe(mutacao).pedido.desistiu = true;
  }, [cliente, id]);
  // Sair da conversa com o diálogo aberto é o mesmo que fechá-lo.
  useEffect(() => desistir, [desistir]);

  return {
    ultimo,
    criar: () => comecar("criar"),
    revogar: () => comecar("revogar"),
    /** O diálogo abriu: confere com a API se o link ainda é o que está na tela. */
    abrir: () => reler(cliente, id),
    fechar() {
      desistir();
      // O desfecho que já estava na tela foi visto. O que ainda vier, não.
      if (ultimo !== null && ultimo.estado !== "pending") ultimo.pedido.visto = true;
    },
  };
}
