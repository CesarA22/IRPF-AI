"use client";

import { useQueryClient } from "@tanstack/react-query";
import { createContext, use, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { Conversador } from "./conversador";
import type { Turno } from "./turno";

const Contexto = createContext<Conversador | null>(null);

/**
 * Um Conversador para a aba, acima das telas: o turno segue quando a pessoa troca de conversa.
 * Ao desmontar (a aba saiu do app), os pedidos em curso são interrompidos.
 */
export function ProvedorDoChat({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [conversador] = useState(() => new Conversador({ queryClient }));
  useEffect(() => () => conversador.encerrar(), [conversador]);
  return <Contexto value={conversador}>{children}</Contexto>;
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
