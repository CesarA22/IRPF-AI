"use client";

import {
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type Mutation,
  type MutationStatus,
  type QueryClient,
  type RefetchOptions,
} from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";
import { api, ErroApi, irParaLogin, pedir, sessaoExpirou } from "./cliente";
import { chaves } from "./conversas";
import type { Conversa, LinkPublico, PaginaConversas } from "./tipos";

/** O formato do token: 32 bytes em base64 de URL. É o mesmo que a página pública aceita. */
const TOKEN = /^[A-Za-z0-9_-]{43}$/;

/**
 * Por quanto tempo a API ainda pode gravar um pedido que ficou sem resposta. Ela desiste antes: a
 * sessão, a conexão e cada comando ao banco têm prazo, e a soma deles não passa de 102 segundos.
 */
const PODE_GRAVAR_MS = 120_000;
/** De quanto em quanto tempo a conversa é relida enquanto um pedido desses pode mudar o link. */
const RELEITURA_MS = 5_000;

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
  void reler(cliente, id);
}

/**
 * Lê a conversa de novo. Uma leitura que já estava a caminho traria o estado de antes: ela é
 * cancelada. O que está na tela fica até a resposta chegar.
 */
function reler(cliente: QueryClient, id: string, opcoes?: RefetchOptions): Promise<void> {
  return cliente.invalidateQueries({ queryKey: chaves.conversa(id) }, opcoes);
}

/**
 * Até quando a API ainda pode gravar o pedido que falhou. Zero se ela o recusou: só um 4xx garante
 * que nada foi feito. Com a conexão caída ou um 5xx, ela pode já ter gravado, ou gravar em seguida.
 */
const gravavelAte = (erro: unknown) =>
  erro instanceof ErroApi && erro.status < 500 ? 0 : Date.now() + PODE_GRAVAR_MS;

/** Um pedido de compartilhamento. É guardado com a operação e vale também com o diálogo fechado. */
class Pedido {
  /** A pessoa saiu antes de o pedido terminar: o link que nascer dele é revogado em seguida. */
  desistiu = false;
  /** O link que estava na tela (null: nenhum) quando o diálogo fechou já com o desfecho do pedido. */
  visto?: string | null;
  /** O link que nasceu deste pedido: o que a API devolveu, ou o que apareceu depois, sem resposta. */
  token: string | null = null;
  /** Até quando a criação que ficou sem resposta ainda pode pôr um link no ar. Zero: não pode. */
  criaAte = 0;
  /** Até quando a revogação que ficou sem resposta ainda pode tirar do ar o link que houver. */
  revogaAte = 0;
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
 * - **Nenhum pedido começa com o diálogo fechado.** Ele continua na página, com o foco, enquanto sai da
 *   tela: a tecla ou o toque a mais é de quem já desistiu.
 * - **Nada muda na tela antes de a API responder.** O link só aparece quando existe, e só some
 *   quando foi revogado. Se o pedido falha, a conversa é lida de novo: a rede pode ter caído
 *   depois de a API fazer o que foi pedido.
 * - **Fechar o diálogo, ou sair da conversa, cancela a criação em curso.** Interromper o pedido no
 *   navegador não bastaria, porque a API pode já tê-lo recebido. Por isso a resposta é esperada, e
 *   o link que nasceu é revogado como parte da mesma operação. A revogação em curso não se cancela:
 *   sair não pode deixar no ar um link que a pessoa mandou tirar.
 * - **Um pedido sem resposta não é um pedido que falhou**: a API pode gravá-lo depois da releitura, e
 *   até depois dos pedidos seguintes. Enquanto pode, a conversa é relida de tempos em tempos. Com uma
 *   criação nesse estado e nenhum link na tela, há dúvida, e nada pode afirmar que não há link. Ela
 *   acaba quando o link aparece, ou com uma leitura sem link que começou depois do prazo da API.
 */
export function useLinkPublico({ id, compartilhamento: link }: Conversa) {
  const cliente = useQueryClient();
  const aberto = useRef(false);

  const { mutate } = useMutation({
    mutationKey: daConversa(id).mutationKey,
    // Sem rede, falha na hora. O padrão guardaria o pedido e o enviaria quando a rede voltasse.
    networkMode: "always",
    // O desfecho espera quem fechou o diálogo antes dele: uma revogação que falhou não se perde.
    gcTime: Infinity,
    mutationFn: async (pedido: Pedido) => {
      let semResposta: unknown;
      if (pedido.acao === "criar") {
        try {
          const criado = await criarLink(id);
          pedido.token = criado.token;
          gravar(cliente, id, criado);
        } catch (erro) {
          pedido.criaAte = gravavelAte(erro);
          if (!pedido.desistiu) throw erro;
          semResposta = erro;
        }
        if (!pedido.desistiu) return;
      }
      try {
        await revogarLink(id);
      } catch (erro) {
        pedido.revogaAte = gravavelAte(erro);
        throw erro;
      }
      gravar(cliente, id, null);
      // A revogação pode ter chegado antes da criação que ficou sem resposta, e não a desfez.
      if (pedido.criaAte > 0) throw semResposta;
    },
    onError: (erro) => {
      // Sessão que caiu no meio: a tela de login é o único caminho, como nas leituras.
      if (sessaoExpirou(erro)) irParaLogin();
      else void reler(cliente, id);
    },
  });

  const pedidos = useMutationState({ filters: daConversa(id), select: pedidoDe });
  const ultimo = pedidos.at(-1) ?? null;

  const criaAte = Math.max(0, ...pedidos.map(({ pedido }) => pedido.criaAte));
  const revogaAte = Math.max(0, ...pedidos.map(({ pedido }) => pedido.revogaAte));

  // A releitura por causa dos pedidos sem resposta. O que ela guarda é quando começou a última que a
  // API respondeu: o que a própria tela grava na conversa em cache não conta como leitura.
  const { data: lidaEm = 0 } = useQuery({
    queryKey: ["compartilhar", id, "releitura"],
    queryFn: async () => {
      const comecou = Date.now();
      await reler(cliente, id, { throwOnError: true });
      return comecou;
    },
    enabled: ({ state: { data = 0 } }) => data < Math.max(criaAte, revogaAte),
    refetchInterval: RELEITURA_MS,
    retry: false,
    gcTime: Infinity,
  });

  /** Não há link na tela, e uma criação sem resposta ainda pode ter posto um no ar. */
  const emDuvida = link === null && lidaEm < criaAte;

  function comecar(acao: Pedido["acao"]) {
    if (!aberto.current || cliente.isMutating(daConversa(id)) > 0) return;
    // O link que nenhuma resposta trouxe nasceu de uma criação que ficou sem ela. Essa terminou, e não
    // põe outro no ar; as demais ainda podem. Não dá para saber qual foi: vale a de prazo menor.
    if (link !== null && pedidos.every(({ pedido }) => pedido.token !== link.token)) {
      const gravada = pedidos.find(({ pedido }) => pedido.criaAte > 0);
      if (gravada) {
        gravada.pedido.token = link.token;
        gravada.pedido.criaAte = 0;
      }
    }
    mutate(new Pedido(acao));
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
    emDuvida,
    /** A pessoa já viu o desfecho do último pedido, com o link que está na tela agora. */
    visto: ultimo !== null && ultimo.pedido.visto === (link?.token ?? null),
    criar: () => comecar("criar"),
    revogar: () => comecar("revogar"),
    /** O diálogo abriu: confere com a API se o link ainda é o que está na tela. */
    abrir() {
      aberto.current = true;
      void reler(cliente, id);
    },
    fechar() {
      aberto.current = false;
      desistir();
      // O desfecho que já estava na tela foi visto. O que ainda vier, não, nem o que está em dúvida.
      if (ultimo !== null && ultimo.estado !== "pending" && !emDuvida) {
        ultimo.pedido.visto = link?.token ?? null;
      }
    },
  };
}
