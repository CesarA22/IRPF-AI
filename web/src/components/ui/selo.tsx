import type { ReactNode } from "react";
import { cx } from "@/lib/cx";

type Tom = "neutro" | "destaque" | "sucesso" | "aviso" | "perigo";

const TONS: Record<Tom, string> = {
  neutro: "bg-hover text-fg-muted",
  destaque: "bg-accent-bg text-accent",
  sucesso: "bg-success-bg text-success",
  aviso: "bg-warning-bg text-warning",
  perigo: "bg-danger-bg text-danger",
};

/** Rótulo curto de estado. O texto sempre diz o estado: a cor só reforça. */
export function Selo({
  tom = "neutro",
  className,
  children,
}: {
  tom?: Tom;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={cx(
        "inline-flex h-4.5 items-center rounded-xs px-1.5 text-2xs font-medium whitespace-nowrap",
        TONS[tom],
        className,
      )}
    >
      {children}
    </span>
  );
}
