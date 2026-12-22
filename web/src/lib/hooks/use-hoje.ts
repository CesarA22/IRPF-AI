"use client";

import { useSyncExternalStore } from "react";

const MINUTO_MS = 60_000;

function inicioDeHoje(): number {
  const agora = new Date();
  return new Date(agora.getFullYear(), agora.getMonth(), agora.getDate()).getTime();
}

function assinar(avisar: () => void) {
  // O valor só muda na virada do dia; conferir a cada minuto basta.
  const relogio = window.setInterval(avisar, MINUTO_MS);
  return () => window.clearInterval(relogio);
}

/**
 * Início do dia de hoje no fuso do navegador (ms), ou null no servidor. A lista de conversas
 * agrupa por dia do calendário, e o servidor não sabe o fuso de quem lê.
 */
export function useHoje(): number | null {
  return useSyncExternalStore(assinar, inicioDeHoje, () => null);
}
