"use client";

import { useId, useRef, type KeyboardEvent, type Ref } from "react";
import { Botao } from "@/components/ui/botao";
import type { ConversaResumo } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import { excessoDoNome, MAXIMO_DO_NOME, type Edicao } from "@/lib/chat/edicoes";
import { useEdicoes } from "@/lib/chat/provedor";
import { cx } from "@/lib/cx";
import { useAnunciar } from "./anuncios";

const FALHOU = "Não foi possível confirmar o novo nome.";

interface Props {
  /** O campo, para a linha levar o foco a ele quando a pessoa o abre. */
  ref: Ref<HTMLInputElement>;
  conversa: ConversaResumo;
  edicao: Edicao;
  /** O foco entrou na edição ou saiu dela. */
  aoMudarOFoco: (dentro: boolean) => void;
}

/**
 * O nome da conversa em edição, no lugar dele na lista. Enter e sair do campo gravam; Esc desiste. O
 * que a API não confirmou espera a pessoa: nada é reenviado sozinho.
 */
export function Renomear({ ref, conversa, edicao, aoMudarOFoco }: Props) {
  const edicoes = useEdicoes();
  const anunciar = useAnunciar();
  const form = useRef<HTMLFormElement>(null);
  const idDoAviso = useId();
  const { texto, fase } = edicao;
  const gravando = fase === "gravando";
  const passou = excessoDoNome(texto);
  const aviso =
    passou !== null
      ? `O nome passou do limite de ${MAXIMO_DO_NOME} caracteres.`
      : fase === "falhou"
        ? FALHOU
        : null;

  async function gravar() {
    const desfecho = await edicoes.gravar(conversa.id, textoLegivel(conversa.titulo));
    if (desfecho === "confirmada") anunciar("Conversa renomeada.");
    // Com o campo à vista, quem avisa é o texto sob ele. Ele sai da tela com a gaveta, e fica inerte com a
    // barra recolhida.
    else if (desfecho === "falhou" && (form.current === null || form.current.closest("[inert]")))
      anunciar(FALHOU);
  }

  function aoTeclar(evento: KeyboardEvent) {
    if (evento.key === "Escape" && !evento.nativeEvent.isComposing) edicoes.desistir(conversa.id);
  }

  return (
    <form
      ref={form}
      tabIndex={-1}
      className="outline-none"
      onSubmit={(evento) => {
        evento.preventDefault();
        void gravar();
      }}
      onFocus={() => aoMudarOFoco(true)}
      onBlur={({ currentTarget, relatedTarget }) =>
        aoMudarOFoco(currentTarget.contains(relatedTarget) || currentTarget.contains(document.activeElement))
      }
      onKeyDown={aoTeclar}
    >
      <input
        ref={ref}
        value={texto}
        onChange={(evento) => edicoes.escrever(conversa.id, evento.target.value)}
        onBlur={(evento) => {
          // Ainda é o elemento ativo: quem perdeu o foco foi a janela, e a pessoa volta ao campo como o
          // deixou. Inerte: foi a linha que saiu daqui, e não a pessoa.
          const daPessoa = document.activeElement !== evento.target && !evento.target.closest("[inert]");
          if (fase === "escrevendo" && daPessoa) void gravar();
        }}
        readOnly={gravando}
        autoComplete="off"
        enterKeyHint="done"
        aria-label="Nome da conversa"
        aria-busy={gravando}
        aria-invalid={aviso !== null}
        aria-describedby={aviso === null ? undefined : idDoAviso}
        className={cx(
          "block h-8 w-full rounded-sm bg-canvas px-2 text-sm outline-2 -outline-offset-2 outline-line-strong focus-visible:outline-focus pointer-coarse:h-10 pointer-coarse:text-lg",
          gravando ? "text-fg-muted" : "text-fg",
        )}
      />
      {aviso === null ? null : (
        <div className="flex animate-fade-in flex-col items-start gap-1.5 px-2 pt-1.5 pb-2">
          <p className="text-xs text-danger">
            {/* A contagem fica fora do alerta, que é anunciado uma vez, e não a cada tecla. */}
            <span id={idDoAviso} role="alert">
              {aviso}
            </span>
            {passou === null ? null : (
              <>
                {" "}
                <span className="whitespace-nowrap tabular-nums">Ele tem {passou}.</span>
              </>
            )}
          </p>
          {passou !== null ? null : (
            <div className="flex gap-1">
              <Botao
                tamanho="sm"
                className="pointer-coarse:h-10"
                onClick={({ detail }) => {
                  // O botão some com a nova tentativa, e o foco precisa continuar na edição. Quem usa o
                  // teclado volta ao campo; no toque, o campo abriria o teclado do celular.
                  (detail === 0 ? form.current?.querySelector("input") : form.current)?.focus();
                  void gravar();
                }}
              >
                Tentar de novo
              </Botao>
              <Botao
                variante="quieto"
                tamanho="sm"
                className="pointer-coarse:h-10"
                onClick={() => edicoes.desistir(conversa.id)}
              >
                Desistir
              </Botao>
            </div>
          )}
        </div>
      )}
    </form>
  );
}
