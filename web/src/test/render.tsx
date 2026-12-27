import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, type RenderResult } from "@testing-library/react";
import { MotionConfig } from "motion/react";
import { Tooltip } from "radix-ui";
import type { ReactElement, ReactNode } from "react";
import { ProvedorDeAnuncios } from "@/components/shell/anuncios";
import { PADROES_DAS_CONSULTAS } from "@/lib/api/consultas";
import { ProvedorDoChat } from "@/lib/chat/provedor";

/**
 * Renderiza com os provedores do app, sem repetição de consulta e sem animação. Os provedores
 * entram como `wrapper`: o `rerender` troca só o elemento, e o que está montado continua montado.
 */
export function renderizar(elemento: ReactElement): RenderResult & { queryClient: QueryClient } {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { ...PADROES_DAS_CONSULTAS, retry: false },
      mutations: { retry: false },
    },
  });
  function Provedores({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queryClient}>
        <MotionConfig reducedMotion="always" transition={{ duration: 0 }}>
          <Tooltip.Provider>
            <ProvedorDoChat>
              <ProvedorDeAnuncios>{children}</ProvedorDeAnuncios>
            </ProvedorDoChat>
          </Tooltip.Provider>
        </MotionConfig>
      </QueryClientProvider>
    );
  }
  return Object.assign(render(elemento, { wrapper: Provedores }), { queryClient });
}

/** A região única de avisos do app, a que o leitor de tela acompanha. */
export function regiaoDeAnuncios(): HTMLElement {
  const regiao = document.querySelector<HTMLElement>('[role="status"][aria-live]');
  if (regiao === null) throw new Error("a região de anúncios não está na página");
  return regiao;
}

/** Para procurar um texto só no que se vê: a região de avisos repete o que está na tela. */
export const NA_TELA = { ignore: "[aria-live] *" };

/** O que o leitor de tela ouve daqui em diante: cada texto que entra na região, na ordem. */
export function ouvirAnuncios(): string[] {
  const regiao = regiaoDeAnuncios();
  const ouvidos: string[] = [];
  const observador = new MutationObserver((mudancas) => {
    for (const mudanca of mudancas) for (const no of mudanca.addedNodes) ouvidos.push(no.textContent ?? "");
  });
  observador.observe(regiao, { childList: true, subtree: true, characterData: true });
  return ouvidos;
}
