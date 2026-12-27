import { useId, type ComponentProps, type ReactNode } from "react";
import { cx } from "@/lib/cx";

interface PropsDoCampo extends Omit<ComponentProps<"input">, "id"> {
  rotulo: string;
  /** O que ajuda a preencher. Fica embaixo do campo, e o leitor de tela a lê com ele. */
  ajuda?: string;
  /** O que está errado, no lugar da ajuda. `null` guarda o lugar: quando o erro vem, nada se move. */
  erro?: string | null;
  linhasDaAjuda?: 1 | 2;
  /** No fim da linha do rótulo. */
  acao?: ReactNode;
}

/** Campo de texto com rótulo visível. No toque o texto tem 16 px, para o iOS não dar zoom. */
export function Campo({ rotulo, ajuda, erro, linhasDaAjuda = 1, acao, className, ...props }: PropsDoCampo) {
  const id = useId();
  const temAjuda = ajuda !== undefined || erro !== undefined;
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-3">
        <label htmlFor={id} className="text-sm font-medium text-fg-muted">
          {rotulo}
        </label>
        {acao}
      </div>
      <input
        id={id}
        aria-invalid={erro ? true : undefined}
        aria-describedby={temAjuda ? `${id}-ajuda` : undefined}
        className={cx(
          "h-10 rounded-md border border-line-strong bg-sunken px-3 text-base text-fg transition-colors placeholder:text-fg-subtle focus-visible:border-focus focus-visible:-outline-offset-1 pointer-coarse:text-lg",
          className,
        )}
        {...props}
      />
      {temAjuda ? (
        <p
          id={`${id}-ajuda`}
          className={cx(
            "text-sm",
            linhasDaAjuda === 2 ? "min-h-10" : "min-h-5",
            erro ? "text-danger" : "text-fg-muted",
          )}
        >
          {erro ?? ajuda}
        </p>
      ) : null}
    </div>
  );
}
