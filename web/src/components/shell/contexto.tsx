"use client";

import { createContext, use } from "react";

export interface ControlesDoShell {
  lateralAberta: boolean;
  alternarLateral: () => void;
  abrirMenu: () => void;
}

export const ContextoDoShell = createContext<ControlesDoShell | null>(null);

export function useShell(): ControlesDoShell {
  const controles = use(ContextoDoShell);
  if (!controles) throw new Error("useShell precisa estar dentro de <Shell>");
  return controles;
}
