"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useRenomear } from "@/lib/api/edicao";
import type { ConversaResumo } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import { cx } from "@/lib/cx";
import { useAnunciar } from "./anuncios";

/** O teto do nome na API. */
const MAXIMO = 120;

interface Props {
  conversa: ConversaResumo;
  /** A edição acabou, com nome novo ou sem ele. `noCampo`: o foco ainda estava aqui. */
  aoSair: (noCampo: boolean) => void;
}

/**
 * O nome da conversa em edição, no lugar dele na lista. Enter e sair do campo gravam; Esc desiste.
 * Vazio, ou sem mudança, não há o que gravar.
 */
export function Renomear({ conversa, aoSair }: Props) {
  const anunciar = useAnunciar();
  const { mutate, reset, isPending, isError } = useRenomear(conversa.id);
  const atual = textoLegivel(conversa.titulo);
  // O título automático pode chegar com o campo aberto: o que a pessoa não mudou não é nome dela.
  const [inicial] = useState(atual);
  const [nome, setNome] = useState(inicial);
  const campo = useRef<HTMLInputElement>(null);
  const idDoErro = useId();

  useEffect(() => {
    campo.current?.focus();
    campo.current?.select();
  }, []);

  const noCampo = () => document.activeElement === campo.current;

  function salvar() {
    if (isPending) return;
    const novo = nome.trim();
    if (novo === "" || novo === inicial || novo === atual) return aoSair(noCampo());
    mutate(novo, {
      onSuccess: () => {
        anunciar("Conversa renomeada.");
        aoSair(noCampo());
      },
    });
  }

  function aoPerderFoco() {
    // Quem perdeu o foco foi a janela: a pessoa volta ao campo como o deixou.
    if (noCampo()) return;
    // O mesmo nome acabou de falhar: só tenta de novo quem pedir.
    if (!isError) salvar();
  }

  function aoTeclar(evento: KeyboardEvent) {
    if (evento.key === "Escape" && !evento.nativeEvent.isComposing && !isPending) aoSair(true);
  }

  return (
    <form
      onSubmit={(evento) => {
        evento.preventDefault();
        salvar();
      }}
    >
      <input
        ref={campo}
        value={nome}
        onChange={(evento) => {
          setNome(evento.target.value);
          if (isError) reset();
        }}
        onBlur={aoPerderFoco}
        onKeyDown={aoTeclar}
        readOnly={isPending}
        maxLength={MAXIMO}
        autoComplete="off"
        enterKeyHint="done"
        aria-label="Nome da conversa"
        aria-busy={isPending}
        aria-invalid={isError}
        aria-describedby={isError ? idDoErro : undefined}
        className={cx(
          "block h-8 w-full rounded-sm bg-canvas px-2 text-sm outline-2 -outline-offset-2 outline-line-strong focus-visible:outline-focus pointer-coarse:h-10 pointer-coarse:text-lg",
          isPending ? "text-fg-muted" : "text-fg",
        )}
      />
      {isError ? (
        <p id={idDoErro} role="alert" className="animate-fade-in px-2 py-1 text-xs text-danger">
          Não foi possível confirmar o novo nome. Tente de novo.
        </p>
      ) : null}
    </form>
  );
}
