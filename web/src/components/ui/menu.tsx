"use client";

import { DropdownMenu } from "radix-ui";
import { useRef, type ReactElement, type ReactNode } from "react";
import { cx } from "@/lib/cx";

export interface AcaoDoMenu {
  rotulo: string;
  icone: ReactNode;
  /** A ação tira algo da pessoa. O nome dela já diz isso; a cor só reforça. */
  perigo?: boolean;
  /** Começa com o menu já fora da tela, e é ela que decide para onde vai o foco. */
  aoEscolher: () => void;
}

/** Menu de ações. Fechado com Esc, o foco volta ao botão que o abriu. */
export function Menu({ gatilho, acoes }: { gatilho: ReactElement; acoes: readonly AcaoDoMenu[] }) {
  const escolhida = useRef<AcaoDoMenu | null>(null);
  return (
    // Sem modal: ele esconderia do leitor de tela a página inteira, com o que nela recebe foco.
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger asChild>{gatilho}</DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          sideOffset={4}
          collisionPadding={8}
          onCloseAutoFocus={(evento) => {
            const acao = escolhida.current;
            escolhida.current = null;
            if (acao === null) return;
            evento.preventDefault();
            acao.aoEscolher();
          }}
          className="z-50 min-w-40 animate-pop-in rounded-md bg-overlay p-1 shadow-overlay outline-none"
        >
          {acoes.map((acao) => (
            <DropdownMenu.Item
              key={acao.rotulo}
              onSelect={() => {
                escolhida.current = acao;
              }}
              className={cx(
                "flex h-8 items-center gap-2 rounded-sm px-2 text-sm outline-none select-none data-highlighted:bg-active pointer-coarse:h-10",
                acao.perigo ? "text-danger" : "text-fg",
              )}
            >
              <span className={acao.perigo ? undefined : "text-fg-subtle"}>{acao.icone}</span>
              {acao.rotulo}
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
