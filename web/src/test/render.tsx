import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, type RenderResult } from "@testing-library/react";
import { MotionConfig } from "motion/react";
import { Tooltip } from "radix-ui";
import type { ReactElement, ReactNode } from "react";
import { ProvedorDoChat } from "@/lib/chat/provedor";

/**
 * Renderiza com os provedores do app, sem repetição de consulta e sem animação. Os provedores
 * entram como `wrapper`: o `rerender` troca só o elemento, e o que está montado continua montado.
 */
export function renderizar(elemento: ReactElement): RenderResult {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  function Provedores({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queryClient}>
        <MotionConfig reducedMotion="always" transition={{ duration: 0 }}>
          <Tooltip.Provider>
            <ProvedorDoChat>{children}</ProvedorDoChat>
          </Tooltip.Provider>
        </MotionConfig>
      </QueryClientProvider>
    );
  }
  return render(elemento, { wrapper: Provedores });
}
