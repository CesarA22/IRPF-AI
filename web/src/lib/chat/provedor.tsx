"use client";

import { useQueryClient } from "@tanstack/react-query";
import { createContext, use, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { Conversador } from "./conversador";
import { Edicoes, type Edicao } from "./edicoes";
import type { Turno } from "./turno";

const Contexto = createContext<Conversador | null>(null);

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

const ContextoDaChegada = createContext<Chegada | null>(null);

const ContextoDasEdicoes = createContext<Edicoes | null>(null);

/**
 * Um Conversador para a aba, acima das telas: o turno segue quando a pessoa troca de conversa.
 * Ao desmontar (a aba saiu do app), os pedidos em curso são interrompidos.
 */
export function ProvedorDoChat({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [conversador] = useState(() => new Conversador({ queryClient }));
  const [chegada] = useState(novaChegada);
  const [edicoes] = useState(() => new Edicoes(queryClient));
  useEffect(() => () => conversador.encerrar(), [conversador]);
  return (
    <Contexto value={conversador}>
      <ContextoDaChegada value={chegada}>
        <ContextoDasEdicoes value={edicoes}>{children}</ContextoDasEdicoes>
      </ContextoDaChegada>
    </Contexto>
  );
}

/** Os avisos entre o menu, a tela inicial e a tela da conversa criada pela primeira pergunta. */
export function useChegada(): Chegada {
  const chegada = use(ContextoDaChegada);
  if (chegada === null) throw new Error("useChegada precisa do ProvedorDoChat acima dele.");
  return chegada;
}

/** Abrir, escrever, gravar e desistir do nome de uma conversa. */
export function useEdicoes(): Edicoes {
  const edicoes = use(ContextoDasEdicoes);
  if (edicoes === null) throw new Error("useEdicoes precisa do ProvedorDoChat acima dele.");
  return edicoes;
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

/** Enviar, parar, tentar de novo e descartar. */
export function useConversador(): Conversador {
  const conversador = use(Contexto);
  if (conversador === null) throw new Error("useConversador precisa do ProvedorDoChat acima dele.");
  return conversador;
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
