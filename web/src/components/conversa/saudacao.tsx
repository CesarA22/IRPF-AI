"use client";

import { useState } from "react";
import { Simbolo } from "@/components/ui/marca";
import { useSessao } from "@/lib/api/sessao";
import { useHora } from "@/lib/hooks/use-hoje";
import { comoChamar, saudacaoDas } from "@/lib/saudacao";

/**
 * "Boa tarde, Helena", com o símbolo do produto no lugar do ponto. A saudação já vem no HTML. O nome é
 * da sessão, e a frase só termina quando ela responde: com o nome, ou sem ele se a leitura falhar.
 */
export function Saudacao({ horaDoServidor }: { horaDoServidor: number }) {
  const hora = useHora(horaDoServidor);
  const sessao = useSessao();
  // Quem volta a esta tela já tem o nome à mão: não há o que animar.
  const [chegaDepois] = useState(sessao.isPending);
  const nome = comoChamar(sessao.data?.nome ?? "");

  return (
    <span className="block text-2xl font-semibold tracking-tight text-fg-strong">
      {saudacaoDas(hora)}
      {sessao.isPending ? null : (
        <span className={chegaDepois ? "animate-fade-in" : undefined}>
          {nome ? ", " : null}
          {/* O símbolo nunca fica sozinho na linha seguinte: ele e o nome quebram juntos. */}
          <span className="inline-flex max-w-full items-baseline">
            {nome ? <span className="min-w-0 break-words">{nome}</span> : null}
            <Simbolo className="ml-2.5 h-4.25" />
            <span className="sr-only">. </span>
          </span>
        </span>
      )}
    </span>
  );
}
