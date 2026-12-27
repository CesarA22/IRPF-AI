import { emAndamento, type Turno } from "@/lib/chat/turno";
import { cx } from "@/lib/cx";
import { rotuloDoAndamento } from "./rotulos";

/** Três pontos que pulsam um depois do outro: a API está trabalhando. */
function Pontos() {
  const ponto = "size-1 animate-pulse-soft rounded-full bg-accent";
  return (
    <span aria-hidden className="flex items-center gap-1">
      <span className={ponto} />
      <span className={cx(ponto, "[animation-delay:200ms]")} />
      <span className={cx(ponto, "[animation-delay:400ms]")} />
    </span>
  );
}

/**
 * O que a API está fazendo enquanto a resposta não chega, no lugar dela. Só a etapa, nunca o texto: o
 * ADR 0002 retém a resposta até a verificação terminar. O leitor de tela a ouve pelo `Andamento`.
 */
export function Etapa({ turno, className }: { turno: Turno; className?: string }) {
  return (
    <p aria-hidden className={cx("flex items-center gap-2.5 text-sm text-fg-muted", className)}>
      <Pontos />
      {rotuloDoAndamento(turno)}
    </p>
  );
}

/**
 * A etapa, para o leitor de tela anunciar. A região existe desde o começo, vazia, e não muda de lugar:
 * a que entra na página já com o texto, ou é movida com ele, nem sempre é anunciada.
 */
export function Andamento({ turno }: { turno: Turno | null }) {
  return (
    <p role="status" aria-label="Andamento da resposta" className="sr-only">
      {turno !== null && emAndamento(turno) ? rotuloDoAndamento(turno) : null}
    </p>
  );
}
