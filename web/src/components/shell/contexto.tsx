"use client";

import { createContext, use } from "react";

export interface ControlesDoShell {
  lateralAberta: boolean;
  alternarLateral: () => void;
  abrirMenu: () => void;
  /** Para mover o foco: a gaveta o segura até sair da tela. Sem gaveta, a ação é na hora. */
  depoisDoMenu: (acao: () => void) => void;
  /** Volta para a lista principal: é nela que a conversa nova aparece. */
  sairDasArquivadas: () => void;
}

export const ContextoDoShell = createContext<ControlesDoShell | null>(null);

export function useShell(): ControlesDoShell {
  const controles = use(ContextoDoShell);
  if (!controles) throw new Error("useShell precisa estar dentro de <Shell>");
  return controles;
}
