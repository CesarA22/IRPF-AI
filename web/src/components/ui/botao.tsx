import { Tooltip } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cx } from "@/lib/cx";
import { Teclas } from "./tecla";

type Variante = "primario" | "secundario" | "quieto" | "perigo";
type Tamanho = "sm" | "md" | "lg";

const BASE =
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-sm font-medium whitespace-nowrap transition-colors select-none";

const VARIANTES: Record<Variante, string> = {
  primario:
    "bg-brand text-on-brand enabled:hover:bg-brand-hover enabled:active:bg-brand-active disabled:bg-active disabled:text-fg-disabled",
  secundario:
    "border border-line bg-raised text-fg enabled:hover:bg-hover enabled:active:bg-active disabled:text-fg-disabled",
  quieto:
    "text-fg-muted enabled:hover:bg-hover enabled:hover:text-fg enabled:active:bg-active disabled:text-fg-disabled",
  // Só para confirmar o que tira algo da pessoa ou do ar (excluir, revogar). Nunca é a primeira ação.
  perigo:
    "bg-danger-solid text-on-brand enabled:hover:bg-danger-solid/90 enabled:active:bg-danger-solid/80 disabled:bg-active disabled:text-fg-disabled",
};

const TAMANHOS: Record<Tamanho, string> = {
  sm: "h-7 px-2.5 text-sm",
  md: "h-8 px-3 text-base",
  lg: "h-10 px-4 text-base",
};

interface PropsDoBotao extends ComponentProps<"button"> {
  variante?: Variante;
  tamanho?: Tamanho;
}

export function Botao({
  variante = "secundario",
  tamanho = "md",
  type = "button",
  className,
  ...props
}: PropsDoBotao) {
  return (
    <button type={type} className={cx(BASE, VARIANTES[variante], TAMANHOS[tamanho], className)} {...props} />
  );
}

interface PropsDoBotaoIcone extends Omit<ComponentProps<"button">, "aria-label"> {
  /** Nome acessível e texto da dica. Obrigatório: botão só com ícone precisa dizer o que faz. */
  rotulo: string;
  atalho?: readonly string[];
  children: ReactNode;
}

/** Botão só com ícone. Alvo de 32 px no mouse e de 40 px no toque. */
export function BotaoIcone({
  rotulo,
  atalho,
  type = "button",
  className,
  children,
  ...props
}: PropsDoBotaoIcone) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <button
          type={type}
          aria-label={rotulo}
          className={cx(BASE, VARIANTES.quieto, "size-8 pointer-coarse:size-10", className)}
          {...props}
        >
          {children}
        </button>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          sideOffset={6}
          // Fechada, ela sai na hora. Quem passa depressa pelo teclado a veria terminar de entrar por cima de
          // quem já recebeu o foco.
          className="z-50 flex animate-pop-in items-center gap-2 rounded-sm bg-overlay px-2 py-1 text-xs text-fg shadow-overlay data-[state=closed]:animate-none"
        >
          {rotulo}
          {atalho ? <Teclas teclas={atalho} /> : null}
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
