"use client";

import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { LazyMotion, MotionConfig } from "motion/react";
import { Tooltip } from "radix-ui";
import { useEffect, useState, type ReactNode } from "react";
import { ErroApi, irParaLogin, sessaoExpirou } from "@/lib/api/cliente";
import { PADROES_DAS_CONSULTAS } from "@/lib/api/consultas";
import { ProvedorDoChat } from "@/lib/chat/provedor";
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
        ...PADROES_DAS_CONSULTAS,
        // Erro do cliente (4xx) não melhora repetindo; falha de rede ou 5xx ganha 1 tentativa.
        retry: (falhas, erro) => !(erro instanceof ErroApi && erro.status < 500) && falhas < 1,
      },
    },
  });
}

/** O motor de animação chega depois da primeira pintura, em um arquivo separado. */
const carregarAnimacoes = () => import("@/lib/motion-recursos").then((modulo) => modulo.default);

declare global {
  var __webpack_nonce__: string | undefined;
}

export function Provedores({ children, nonce }: { children: ReactNode; nonce?: string }) {
  const [queryClient] = useState(novoQueryClient);
  // O diálogo do Radix trava a rolagem da página com uma folha de estilo criada no navegador, e a
  // biblioteca que a cria lê o nonce desta variável global. Sem ele, a política de conteúdo
  // bloqueia a folha e a página rola por trás da gaveta. O efeito roda antes de qualquer clique.
  useEffect(() => {
    if (nonce) globalThis.__webpack_nonce__ = nonce;
  }, [nonce]);
  return (
    <QueryClientProvider client={queryClient}>
      {/* reducedMotion="user": quem pede menos movimento fica só com opacidade. */}
      <MotionConfig reducedMotion="user" transition={transicao.base} nonce={nonce}>
        {/* strict: só os componentes `m` (leves) são aceitos; `motion.*` traria o motor inteiro. */}
        <LazyMotion features={carregarAnimacoes} strict>
          <Tooltip.Provider delayDuration={400} skipDelayDuration={150}>
            {/* Acima das telas: a pergunta enviada segue quando a pessoa troca de conversa. */}
            <ProvedorDoChat>{children}</ProvedorDoChat>
          </Tooltip.Provider>
        </LazyMotion>
      </MotionConfig>
    </QueryClientProvider>
  );
}
