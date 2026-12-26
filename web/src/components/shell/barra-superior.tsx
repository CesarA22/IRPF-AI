"use client";

import type { ReactNode } from "react";
import { BotaoIcone } from "@/components/ui/botao";
import { IconeBarraLateral, IconeMenu } from "@/components/ui/icones";
import { useNomeSemConfirmacao } from "@/lib/chat/provedor";
import { useShell } from "./contexto";

/** Faixa do topo da área de conteúdo: abre o menu, mostra o título e as ações da tela. */
export function BarraSuperior({ titulo, children }: { titulo?: ReactNode; children?: ReactNode }) {
  const { lateralAberta, alternarLateral, abrirMenu } = useShell();
  // O aviso de verdade está na lista, que estes botões abrem.
  const pendente = useNomeSemConfirmacao();
  const rotulo = (acao: string) => (pendente ? `${acao}: há um nome sem confirmação` : acao);
  // No canto do ícone, que fica no centro do botão em qualquer tamanho.
  const sinal = pendente ? (
    <span
      aria-hidden
      className="absolute top-1/2 left-1/2 -mt-3 ml-1 size-2 rounded-full bg-danger ring-2 ring-canvas"
    />
  ) : null;
  return (
    <header className="flex h-12 shrink-0 items-center gap-1 px-2">
      <BotaoIcone
        data-abre-a-lista
        rotulo={rotulo("Abrir menu")}
        className="relative lg:hidden"
        onClick={abrirMenu}
      >
        <IconeMenu />
        {sinal}
      </BotaoIcone>
      {lateralAberta ? null : (
        <BotaoIcone
          data-abre-a-lista
          rotulo={rotulo("Abrir barra lateral")}
          className="relative max-lg:hidden"
          onClick={alternarLateral}
        >
          <IconeBarraLateral />
          {sinal}
        </BotaoIcone>
      )}
      <div className="min-w-0 flex-1 px-2">{titulo}</div>
      {children ? <div className="flex shrink-0 items-center gap-1">{children}</div> : null}
    </header>
  );
}
