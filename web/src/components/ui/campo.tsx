import { useId, type ComponentProps } from "react";
import { cx } from "@/lib/cx";

interface PropsDoCampo extends Omit<ComponentProps<"input">, "id"> {
  rotulo: string;
}

/** Campo de texto com rótulo visível. No toque o texto tem 16 px, para o iOS não dar zoom. */
export function Campo({ rotulo, className, ...props }: PropsDoCampo) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm font-medium text-fg-muted">
        {rotulo}
      </label>
      <input
        id={id}
        className={cx(
          "h-10 rounded-md border border-line-strong bg-sunken px-3 text-base text-fg transition-colors placeholder:text-fg-subtle focus-visible:border-focus focus-visible:-outline-offset-1 pointer-coarse:text-lg",
          className,
        )}
        {...props}
      />
    </div>
  );
}
