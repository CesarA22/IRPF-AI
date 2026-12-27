"use client";

import { createContext, use, useState, type ReactNode } from "react";

type Anunciar = (texto: string) => void;

const Contexto = createContext<Anunciar | null>(null);

/** Sobra para o leitor de tela pegar o aviso. Depois ele sai, para ninguém o ler fora de hora. */
const NA_REGIAO_MS = 5_000;

/**
 * A região que o leitor de tela acompanha, uma só para o app. Ela já está na página, vazia, antes de
 * qualquer aviso, e continua nela quando a tela troca: a região que nasce com o texto, ou que some no
 * meio do caminho, nem sempre é anunciada.
 *
 * Cada aviso entra como um nó novo, ao lado dos que acabaram de entrar: o mesmo texto duas vezes seguidas
 * é lido duas vezes, e dois avisos no mesmo instante são lidos os dois.
 */
export function ProvedorDeAnuncios({ children }: { children: ReactNode }) {
  const [avisos, setAvisos] = useState<readonly { vez: number; texto: string }[]>([]);
  const [anunciar] = useState<Anunciar>(() => {
    let vez = 0;
    return (texto: string) => {
      const aviso = { vez: ++vez, texto };
      setAvisos((antes) => [...antes, aviso]);
      setTimeout(() => setAvisos((antes) => antes.filter((a) => a !== aviso)), NA_REGIAO_MS);
    };
  });
  return (
    <Contexto value={anunciar}>
      {children}
      {/* O diálogo aberto esconde do leitor de tela tudo o que está atrás dele, menos o que tem
          `aria-live`: o `role` sozinho não basta. Ele também manda ler a região inteira a cada mudança,
          e aqui só interessa o que entrou. */}
      <div role="status" aria-live="polite" aria-atomic="false" className="sr-only">
        {avisos.map(({ vez, texto }) => (
          <p key={vez}>{texto}</p>
        ))}
      </div>
    </Contexto>
  );
}

/**
 * Diz algo ao leitor de tela, sem mexer na tela nem no foco. Um acontecimento, uma chamada: quem chama é
 * quem recebeu o desfecho, e não o componente que mostra o texto, que pode entrar na página outra vez.
 */
export function useAnunciar(): Anunciar {
  const anunciar = use(Contexto);
  if (anunciar === null) throw new Error("useAnunciar precisa estar dentro de <ProvedorDeAnuncios>");
  return anunciar;
}
