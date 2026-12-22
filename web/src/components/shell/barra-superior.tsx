"use client";

import type { ReactNode } from "react";
import { BotaoIcone } from "@/components/ui/botao";
import { IconeBarraLateral, IconeMenu } from "@/components/ui/icones";
import { useShell } from "./contexto";

/** Faixa do topo da área de conteúdo: abre o menu, mostra o título e as ações da tela. */
export function BarraSuperior({ titulo, children }: { titulo?: ReactNode; children?: ReactNode }) {
  const { lateralAberta, alternarLateral, abrirMenu } = useShell();
  return (
    <header className="flex h-12 shrink-0 items-center gap-1 px-2">
      <BotaoIcone rotulo="Abrir menu" className="lg:hidden" onClick={abrirMenu}>
        <IconeMenu />
      </BotaoIcone>
      {lateralAberta ? null : (
        <BotaoIcone rotulo="Abrir barra lateral" className="max-lg:hidden" onClick={alternarLateral}>
          <IconeBarraLateral />
        </BotaoIcone>
      )}
      <div className="min-w-0 flex-1 px-2">{titulo}</div>
      {children ? <div className="flex shrink-0 items-center gap-1">{children}</div> : null}
    </header>
  );
}
