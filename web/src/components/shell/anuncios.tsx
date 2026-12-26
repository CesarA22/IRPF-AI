"use client";

import { createContext, use, useState, type ReactNode } from "react";

type Anunciar = (texto: string) => void;

const Contexto = createContext<Anunciar | null>(null);

/**
 * A região que o leitor de tela acompanha, uma só para o app. Ela já está na página, vazia, antes de
 * qualquer aviso, e continua nela quando a tela troca: a região que nasce com o texto, ou que some no
 * meio do caminho, nem sempre é anunciada.
 */
export function ProvedorDeAnuncios({ children }: { children: ReactNode }) {
  const [anuncio, setAnuncio] = useState({ texto: "", vez: 0 });
  const [anunciar] = useState<Anunciar>(
    () => (texto: string) => setAnuncio(({ vez }) => ({ texto, vez: vez + 1 })),
  );
  return (
    <Contexto value={anunciar}>
      {children}
      {/* O diálogo aberto esconde do leitor de tela tudo o que está atrás dele, menos o que tem
          `aria-live`. O `role` sozinho não basta. */}
      <p role="status" aria-live="polite" className="sr-only">
        {/* Cada aviso entra como um nó novo: o mesmo texto duas vezes seguidas é lido duas vezes. */}
        {anuncio.texto ? <span key={anuncio.vez}>{anuncio.texto}</span> : null}
      </p>
    </Contexto>
  );
}

/** Diz algo ao leitor de tela, sem mexer na tela nem no foco. */
export function useAnunciar(): Anunciar {
  const anunciar = use(Contexto);
  if (anunciar === null) throw new Error("useAnunciar precisa estar dentro de <ProvedorDeAnuncios>");
  return anunciar;
}
