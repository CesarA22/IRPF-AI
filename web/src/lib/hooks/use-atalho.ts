"use client";

import { useEffect, useEffectEvent } from "react";

interface Atalho {
  /** Letra ou nome da tecla, como em `KeyboardEvent.key` (sem diferenciar maiúsculas). */
  tecla: string;
  /** Ctrl no Windows e no Linux, Cmd no macOS. */
  ctrl?: boolean;
  shift?: boolean;
}

/** Atalho global de teclado. Não dispara durante composição de texto (IME). */
export function useAtalho({ tecla, ctrl = false, shift = false }: Atalho, acao: () => void): void {
  const aoAcionar = useEffectEvent(acao);

  useEffect(() => {
    function aoPressionar(evento: KeyboardEvent) {
      if (evento.isComposing || evento.altKey) return;
      if (evento.key.toLowerCase() !== tecla.toLowerCase()) return;
      if ((evento.ctrlKey || evento.metaKey) !== ctrl || evento.shiftKey !== shift) return;
      evento.preventDefault();
      aoAcionar();
    }
    window.addEventListener("keydown", aoPressionar);
    return () => window.removeEventListener("keydown", aoPressionar);
  }, [tecla, ctrl, shift]);
}
