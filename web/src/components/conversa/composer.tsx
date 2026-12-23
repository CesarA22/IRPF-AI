"use client";

import { useId, useLayoutEffect, useRef, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { IconeEnviar } from "@/components/ui/icones";
import { Teclas } from "@/components/ui/tecla";

const ALTURA_MAXIMA = 200;

/** O lembrete que fica sob o campo quando não há nada mais urgente a dizer. */
export function LembreteDoComposer() {
  return <p>Toda resposta cita as fontes e passa por verificação. Na dúvida, o assistente se abstém.</p>;
}

interface Props {
  valor: string;
  aoMudar: (valor: string) => void;
  /** Recebe a pergunta já sem espaços nas pontas. */
  aoEnviar: (pergunta: string) => void;
  /** Há uma pergunta sendo respondida: dá para escrever a próxima, mas não para enviar. */
  ocupado?: boolean;
  /** O que aparece sob o campo, no lugar do lembrete: o andamento do envio ou o motivo da falha. */
  aviso?: ReactNode;
  focarAoAbrir?: boolean;
}

/** Campo da pergunta. Enter envia; Shift+Enter quebra a linha; cresce até um teto e rola. */
export function Composer({ valor, aoMudar, aoEnviar, ocupado = false, aviso, focarAoAbrir = false }: Props) {
  const id = useId();
  const campo = useRef<HTMLTextAreaElement>(null);
  const pergunta = valor.trim();
  const podeEnviar = pergunta !== "" && !ocupado;

  useLayoutEffect(() => {
    const elemento = campo.current;
    if (!elemento) return;
    elemento.style.height = "auto";
    elemento.style.height = `${Math.min(elemento.scrollHeight, ALTURA_MAXIMA)}px`;
  }, [valor]);

  function enviar(evento?: FormEvent) {
    evento?.preventDefault();
    if (podeEnviar) aoEnviar(pergunta);
  }

  function aoPressionar(evento: KeyboardEvent<HTMLTextAreaElement>) {
    // isComposing: o Enter que confirma uma composição (IME) não envia.
    if (evento.key === "Enter" && !evento.shiftKey && !evento.nativeEvent.isComposing) {
      evento.preventDefault();
      enviar();
    }
  }

  return (
    <div>
      <form
        onSubmit={enviar}
        className="flex flex-col rounded-lg border border-line-strong bg-raised transition-[border-color,box-shadow] focus-within:border-focus focus-within:shadow-[0_0_0_1px_var(--color-focus)] pointer-coarse:flex-row pointer-coarse:items-end"
      >
        <label htmlFor={id} className="sr-only">
          Pergunta
        </label>
        <textarea
          ref={campo}
          id={id}
          rows={1}
          value={valor}
          autoFocus={focarAoAbrir}
          onChange={(evento) => aoMudar(evento.target.value)}
          onKeyDown={aoPressionar}
          placeholder="Faça uma pergunta"
          className="block w-full min-w-0 flex-1 resize-none bg-transparent px-4 pt-3 pb-1 text-md text-fg placeholder:text-fg-subtle focus-visible:outline-none pointer-coarse:py-3 pointer-coarse:text-lg"
        />
        <div className="flex items-center justify-between gap-3 pt-1 pr-2 pb-2 pl-4 pointer-coarse:p-1">
          <p className="flex items-center gap-1.5 text-xs text-fg-subtle pointer-coarse:hidden">
            <Teclas teclas={["Enter"]} /> envia
            <span aria-hidden className="text-fg-disabled">
              ·
            </span>
            <Teclas teclas={["Shift", "Enter"]} /> quebra a linha
          </p>
          <button
            type="submit"
            disabled={!podeEnviar}
            aria-label="Enviar pergunta"
            className="inline-flex size-8 shrink-0 items-center justify-center rounded-sm bg-brand text-on-brand transition-colors enabled:hover:bg-brand-hover enabled:active:bg-brand-active disabled:bg-active disabled:text-fg-disabled pointer-coarse:size-10"
          >
            <IconeEnviar />
          </button>
        </div>
      </form>
      <div className="mt-2 flex min-h-4 flex-col items-center text-center text-xs text-fg-subtle">
        {aviso ?? <LembreteDoComposer />}
      </div>
    </div>
  );
}
