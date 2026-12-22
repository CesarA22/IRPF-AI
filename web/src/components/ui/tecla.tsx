import { cx } from "@/lib/cx";

/** Sequência de teclas de um atalho. Some no toque, onde não há teclado. */
export function Teclas({ teclas, className }: { teclas: readonly string[]; className?: string }) {
  return (
    <span className={cx("inline-flex items-center gap-0.5 pointer-coarse:hidden", className)}>
      {teclas.map((tecla) => (
        <kbd
          key={tecla}
          className="inline-flex h-4.5 min-w-4.5 items-center justify-center rounded-xs border border-line px-1 font-mono text-2xs text-fg-subtle"
        >
          {tecla}
        </kbd>
      ))}
    </span>
  );
}
