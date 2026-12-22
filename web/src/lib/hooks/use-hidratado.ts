"use client";

import { useSyncExternalStore } from "react";

const semAssinatura = () => () => undefined;

/**
 * `false` no HTML que vem do servidor e durante a hidratação; `true` quando a tela já responde a
 * eventos. Serve para não oferecer, antes da hora, um controle que depende do JavaScript.
 */
export function useHidratado(): boolean {
  return useSyncExternalStore(
    semAssinatura,
    () => true,
    () => false,
  );
}
