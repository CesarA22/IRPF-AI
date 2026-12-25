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

interface Props {
  turno: Turno | null;
  /** A resposta da pergunta que esta tela acompanha já chegou. */
  respondida?: boolean;
  className?: string;
}

/**
 * O que a API está fazendo enquanto a resposta não chega. Só a etapa, nunca o texto: o ADR 0002
 * retém a resposta até a verificação terminar. Quando ela chega, quem vê a tela a vê; o leitor de
 * tela fica sabendo por aqui.
 *
 * A região de status existe desde o começo, vazia e fora da vista, para o leitor de tela anunciar
 * cada etapa: uma região criada já com o texto nem sempre é anunciada.
 */
export function Andamento({ turno, respondida = false, className }: Props) {
  const ativo = turno !== null && emAndamento(turno);
  return (
    <p
      role="status"
      aria-label="Andamento da resposta"
      className={ativo ? cx("flex items-center gap-2.5 text-sm text-fg-muted", className) : "sr-only"}
    >
      {ativo ? (
        <>
          <Pontos />
          {rotuloDoAndamento(turno)}
        </>
      ) : respondida ? (
        "Resposta recebida."
      ) : null}
    </p>
  );
}
