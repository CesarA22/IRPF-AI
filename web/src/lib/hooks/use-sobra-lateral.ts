"use client";

import { useEffect, useState, type RefObject } from "react";

interface Sobra {
  /** Há conteúdo escondido à esquerda. */
  antes: boolean;
  /** Há conteúdo escondido à direita. */
  depois: boolean;
}

const SEM_SOBRA: Sobra = { antes: false, depois: false };

/** Diz se um contêiner com rolagem horizontal tem conteúdo fora da vista, e de que lado. */
export function useSobraLateral(alvo: RefObject<HTMLElement | null>): Sobra {
  const [sobra, setSobra] = useState(SEM_SOBRA);

  useEffect(() => {
    const elemento = alvo.current;
    if (!elemento) return;
    const medir = () => {
      const antes = elemento.scrollLeft > 1;
      const depois = elemento.scrollLeft + elemento.clientWidth < elemento.scrollWidth - 1;
      setSobra((atual) => (atual.antes === antes && atual.depois === depois ? atual : { antes, depois }));
    };
    elemento.addEventListener("scroll", medir, { passive: true });
    // O ResizeObserver avisa uma vez ao começar a observar: é a medida inicial.
    const observador = new ResizeObserver(medir);
    observador.observe(elemento);
    return () => {
      elemento.removeEventListener("scroll", medir);
      observador.disconnect();
    };
  }, [alvo]);

  return sobra;
}
