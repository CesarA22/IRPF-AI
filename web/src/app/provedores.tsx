"use client";

import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { LazyMotion, MotionConfig } from "motion/react";
import { Tooltip } from "radix-ui";
import { useState, type ReactNode } from "react";
import { ErroApi, irParaLogin, sessaoExpirou } from "@/lib/api/cliente";
import { transicao } from "@/lib/motion";

/** Sessão vencida (12 h) ou revogada: a tela não tem mais o que mostrar, então vai ao login. */
function aoFalharConsulta(erro: unknown) {
  if (sessaoExpirou(erro)) irParaLogin();
}

function novoQueryClient() {
  return new QueryClient({
    queryCache: new QueryCache({ onError: aoFalharConsulta }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        // Erro do cliente (4xx) não melhora repetindo; falha de rede ou 5xx ganha 1 tentativa.
        retry: (falhas, erro) => !(erro instanceof ErroApi && erro.status < 500) && falhas < 1,
      },
    },
  });
}

/** O motor de animação chega depois da primeira pintura, em um arquivo separado. */
const carregarAnimacoes = () => import("@/lib/motion-recursos").then((modulo) => modulo.default);

export function Provedores({ children }: { children: ReactNode }) {
  const [queryClient] = useState(novoQueryClient);
  return (
    <QueryClientProvider client={queryClient}>
      {/* reducedMotion="user": quem pede menos movimento fica só com opacidade. */}
      <MotionConfig reducedMotion="user" transition={transicao.base}>
        {/* strict: só os componentes `m` (leves) são aceitos; `motion.*` traria o motor inteiro. */}
        <LazyMotion features={carregarAnimacoes} strict>
          <Tooltip.Provider delayDuration={400} skipDelayDuration={150}>
            {children}
          </Tooltip.Provider>
        </LazyMotion>
      </MotionConfig>
    </QueryClientProvider>
  );
}
