"use client";

import { notifyManager, useQueryClient } from "@tanstack/react-query";
import {
  createContext,
  use,
  useCallback,
  useEffect,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { Conversador } from "./conversador";
import { Edicoes, type Edicao } from "./edicoes";
import { Saidas, type AvisoDeSaida, type DaLista } from "./saidas";
import type { Turno } from "./turno";

/**
 * O caminho entre a tela inicial e a da conversa que a primeira pergunta cria.
 *
 * A tela inicial avisa a da conversa de que a pessoa está chegando pelo envio. O turno sozinho não
 * diz isso: uma resposta rápida termina antes de a página da conversa montar, e aí a conversa chega
 * igual a uma aberta pela lista. O aviso vale só para a próxima tela que abrir. Se a pessoa escolhe
 * outro lugar no meio da ida, é essa outra tela que o gasta: abrir a conversa depois, pela lista,
 * não é chegar pelo envio.
 *
 * E o menu avisa a tela inicial do que a pessoa escolheu, para ela não ser levada à conversa nova
 * depois de pedir outra coisa.
 */
export interface Chegada {
  /** A tela inicial vai para a conversa que a pergunta criou, neste turno. */
  anotar(conversaId: string, turnoId: string): void;
  /** O turno do envio que está abrindo esta conversa, ou null se ela foi aberta de outro jeito. */
  turnoDoEnvio(conversaId: string): string | null;
  /** Uma tela abriu, a da conversa ou outra: o aviso não vale mais. */
  esquecer(): void;
  /** A pessoa escolheu um lugar no menu ou pelo atalho. A navegação começa em seguida. */
  escolher(caminho: string): void;
  /** Chama o ouvinte a cada escolha. Devolve a função que para de ouvir. */
  aoEscolher(ouvinte: (caminho: string) => void): () => void;
}

function novaChegada(): Chegada {
  let destino: { conversaId: string; turnoId: string } | null = null;
  const ouvintes = new Set<(caminho: string) => void>();
  return {
    anotar: (conversaId, turnoId) => {
      destino = { conversaId, turnoId };
    },
    turnoDoEnvio: (conversaId) => (destino?.conversaId === conversaId ? destino.turnoId : null),
    esquecer: () => {
      destino = null;
    },
    escolher: (caminho) => ouvintes.forEach((avisar) => avisar(caminho)),
    aoEscolher: (ouvinte) => {
      ouvintes.add(ouvinte);
      return () => void ouvintes.delete(ouvinte);
    },
  };
}

/** O que vive acima das telas, um de cada para a aba. */
interface DaAba {
  conversador: Conversador;
  chegada: Chegada;
  edicoes: Edicoes;
  saidas: Saidas;
}

const Contexto = createContext<DaAba | null>(null);

/**
 * O turno segue quando a pessoa troca de conversa, e o nome em edição e o desfazer continuam quando a
 * lista sai da tela. Ao desmontar (a aba saiu do app), as perguntas em curso são interrompidas, e os prazos
 * das conversas excluídas param de contar.
 */
export function ProvedorDoChat({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [daAba] = useState<DaAba>(() => {
    const conversador = new Conversador({ queryClient });
    // A resposta em andamento segue enquanto dá para desfazer: a conversa volta com ela.
    const saidas = new Saidas(queryClient, (conversaId) => {
      const turno = conversador.daConversa(conversaId);
      if (turno !== null) conversador.descartar(turno.turnoId);
    });
    const edicoes = new Edicoes(queryClient, saidas.renomear);
    return { conversador, chegada: novaChegada(), edicoes, saidas };
  });
  useEffect(
    () => () => {
      daAba.conversador.encerrar();
      daAba.saidas.encerrar();
    },
    [daAba],
  );
  return <Contexto value={daAba}>{children}</Contexto>;
}

function useDaAba(): DaAba {
  const daAba = use(Contexto);
  if (daAba === null) throw new Error("Falta o ProvedorDoChat acima deste componente.");
  return daAba;
}

/** Os avisos entre o menu, a tela inicial e a tela da conversa criada pela primeira pergunta. */
export function useChegada(): Chegada {
  return useDaAba().chegada;
}

/** Abrir, escrever, gravar e desistir do nome de uma conversa. */
export function useEdicoes(): Edicoes {
  return useDaAba().edicoes;
}

/** O nome que a pessoa está dando a esta conversa, ou null se não está. */
export function useEdicaoDa(conversaId: string): Edicao | null {
  const edicoes = useEdicoes();
  return useSyncExternalStore(
    edicoes.assinar,
    () => edicoes.da(conversaId),
    () => null,
  );
}

const NENHUMA: readonly string[] = [];

/** As conversas com o nome em edição, inclusive o que a API não confirmou. */
export function useConversasEmEdicao(): readonly string[] {
  const edicoes = useEdicoes();
  return useSyncExternalStore(edicoes.assinar, edicoes.emEdicao, () => NENHUMA);
}

/** Algum nome ficou sem a confirmação da API e espera a pessoa, na lista. */
export function useNomeSemConfirmacao(): boolean {
  const edicoes = useEdicoes();
  return useSyncExternalStore(edicoes.assinar, edicoes.algumaFalhou, () => false);
}

/** Excluir, arquivar, desfazer e fechar o aviso. */
export function useSaidas(): Saidas {
  return useDaAba().saidas;
}

const NENHUMA_EXCLUIDA: ReadonlySet<string> = new Set();

/** As conversas excluídas nesta aba. Nenhuma tela as mostra, mesmo que o dado delas ainda chegue. */
export function useExcluidas(): ReadonlySet<string> {
  const saidas = useSaidas();
  return useSyncExternalStore(saidas.assinar, saidas.excluidas, () => NENHUMA_EXCLUIDA);
}

/** Há um pedido no ar que tira esta conversa da lista ou a devolve. */
export function useOcupada(conversaId: string): boolean {
  const saidas = useSaidas();
  return useSyncExternalStore(
    saidas.assinar,
    () => saidas.ocupada(conversaId),
    () => false,
  );
}

const NENHUM_AVISO: readonly AvisoDeSaida[] = [];

/** As conversas que acabaram de sair da lista, da mais nova para a mais antiga. */
export function useAvisosDeSaida(): readonly AvisoDeSaida[] {
  const saidas = useSaidas();
  return useSyncExternalStore(saidas.assinar, saidas.avisos, () => NENHUM_AVISO);
}

/**
 * O nome que a tela mostra desta conversa, sempre o de agora. O título automático pode chegar depois de ela
 * sair da lista, e a releitura pode trazer o que a pessoa deu em outra aba.
 */
export function useNomeDe(conversa: DaLista): string {
  const saidas = useSaidas();
  const cache = useQueryClient().getQueryCache();
  const assinar = useCallback(
    (avisar: () => void) => cache.subscribe(notifyManager.batchCalls(avisar)),
    [cache],
  );
  return useSyncExternalStore(
    assinar,
    () => saidas.nomeDe(conversa),
    () => conversa.titulo,
  );
}

/** Enviar, parar, tentar de novo e descartar. */
export function useConversador(): Conversador {
  return useDaAba().conversador;
}

const semTurno = () => null;

/** O turno pelo id que `enviar` devolveu. É como a tela de conversa nova acompanha a primeira pergunta. */
export function useTurno(turnoId: string | null): Turno | null {
  const conversador = useConversador();
  return useSyncExternalStore(
    conversador.assinar,
    () => (turnoId === null ? null : conversador.turno(turnoId)),
    semTurno,
  );
}

/** O turno local da conversa: em andamento, ou parado em erro ou interrupção. null se não há. */
export function useTurnoDaConversa(conversaId: string): Turno | null {
  const conversador = useConversador();
  return useSyncExternalStore(conversador.assinar, () => conversador.daConversa(conversaId), semTurno);
}
