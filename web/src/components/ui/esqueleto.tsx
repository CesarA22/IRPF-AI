import { cx } from "@/lib/cx";

/** Marcador de conteúdo que ainda carrega: pulso de opacidade, sem brilho correndo. */
export function Esqueleto({ className }: { className?: string }) {
  return <span aria-hidden className={cx("block animate-pulse-soft rounded-xs bg-hover", className)} />;
}
