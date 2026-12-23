import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, type RenderResult } from "@testing-library/react";
import { MotionConfig } from "motion/react";
import { Tooltip } from "radix-ui";
import type { ReactElement } from "react";
import { ProvedorDoChat } from "@/lib/chat/provedor";

/** Renderiza com os provedores do app, sem repetição de consulta e sem animação. */
export function renderizar(elemento: ReactElement): RenderResult {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MotionConfig reducedMotion="always" transition={{ duration: 0 }}>
        <Tooltip.Provider>
          <ProvedorDoChat>{elemento}</ProvedorDoChat>
        </Tooltip.Provider>
      </MotionConfig>
    </QueryClientProvider>,
  );
}
