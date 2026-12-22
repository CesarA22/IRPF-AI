"use client";

import { useCallback, useSyncExternalStore } from "react";

/**
 * Resultado de uma media query. No servidor e na hidratação vale `noServidor`, para o HTML
 * inicial ser o mesmo dos dois lados.
 */
export function useMedia(consulta: string, noServidor: boolean): boolean {
  const assinar = useCallback(
    (avisar: () => void) => {
      const lista = window.matchMedia(consulta);
      lista.addEventListener("change", avisar);
      return () => lista.removeEventListener("change", avisar);
    },
    [consulta],
  );
  return useSyncExternalStore(
    assinar,
    () => window.matchMedia(consulta).matches,
    () => noServidor,
  );
}
