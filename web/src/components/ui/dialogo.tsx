"use client";

import { Dialog } from "radix-ui";
import type { ReactNode } from "react";
import { BotaoIcone } from "./botao";
import { IconeFechar } from "./icones";

interface Props {
  aberto: boolean;
  aoMudar: (aberto: boolean) => void;
  /** O botão que abre o diálogo. O foco volta para ele ao fechar. */
  gatilho: ReactNode;
  titulo: string;
  /** O que o diálogo faz, em uma ou duas frases. O leitor de tela lê junto com o título. */
  descricao: string;
  /** Para onde vai o foco ao abrir. Sem isto, vai para o primeiro controle do conteúdo. */
  aoAbrir?: (evento: Event) => void;
  children: ReactNode;
}

/**
 * Diálogo modal, no centro da tela: prende o foco, fecha com Esc ou com o clique fora, e devolve
 * o foco a quem abriu. O botão de fechar vem depois do conteúdo na ordem do teclado: o foco
 * inicial cai na ação do diálogo, e não nele.
 */
export function Dialogo({ aberto, aoMudar, gatilho, titulo, descricao, aoAbrir, children }: Props) {
  return (
    <Dialog.Root open={aberto} onOpenChange={aoMudar}>
      <Dialog.Trigger asChild>{gatilho}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-scrim p-4 data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in">
          <Dialog.Content
            onOpenAutoFocus={aoAbrir}
            className="relative flex w-full max-w-dialogo flex-col gap-4 rounded-lg bg-overlay p-5 shadow-overlay outline-none data-[state=closed]:animate-fade-out data-[state=open]:animate-pop-in"
          >
            <div className="flex flex-col gap-1.5 pr-8">
              <Dialog.Title className="text-lg font-semibold text-fg-strong">{titulo}</Dialog.Title>
              <Dialog.Description className="text-sm text-fg-muted">{descricao}</Dialog.Description>
            </div>
            {children}
            <Dialog.Close asChild>
              <BotaoIcone rotulo="Fechar" className="absolute top-3 right-3">
                <IconeFechar />
              </BotaoIcone>
            </Dialog.Close>
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
