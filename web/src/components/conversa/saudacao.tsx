"use client";

import { useState } from "react";
import { Simbolo } from "@/components/ui/marca";
import { useSessao } from "@/lib/api/sessao";
import { cx } from "@/lib/cx";
import { useHora } from "@/lib/hooks/use-hoje";
import { comoChamar, saudacaoDas } from "@/lib/saudacao";

/**
 * "Boa tarde, Helena", com o símbolo do produto no lugar do ponto. A saudação já vem no HTML. O nome é
 * da sessão, e a frase só termina quando ela responde: com o nome, ou sem ele se a leitura falhar.
 *
 * Ela tem sempre uma linha, e o nome que não cabe termina em reticências. Se quebrasse, o nome que chega
 * depois empurraria o campo e os exemplos debaixo do dedo.
 */
export function Saudacao({ horaDoServidor }: { horaDoServidor: number }) {
  const hora = useHora(horaDoServidor);
  const sessao = useSessao();
  // Quem volta a esta tela já tem o nome à mão: não há o que animar.
  const [chegaDepois] = useState(sessao.isPending);
  const entrada = chegaDepois ? "animate-fade-in" : undefined;
  const nome = comoChamar(sessao.data?.nome ?? "");

  return (
    <span className="flex items-baseline text-2xl font-semibold tracking-tight text-fg-strong">
      <span className="relative truncate">
        {saudacaoDas(hora)}
        {sessao.isPending ? null : (
          <span className={entrada}>
            {nome ? `, ${nome}` : null}
            <span className="sr-only">. </span>
          </span>
        )}
      </span>
      {sessao.isPending ? null : <Simbolo className={cx("ml-2.5 h-4.25", entrada)} />}
    </span>
  );
}
