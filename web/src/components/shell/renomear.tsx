"use client";

import { useId, useRef, type KeyboardEvent, type Ref } from "react";
import { Botao } from "@/components/ui/botao";
import type { ConversaResumo } from "@/lib/api/tipos";
import { tituloLegivel } from "@/lib/chat/cpf";
import { excessoDoNome, MAXIMO_DO_NOME, type Edicao } from "@/lib/chat/edicoes";
import { useEdicoes } from "@/lib/chat/provedor";
import { cx } from "@/lib/cx";
import { useAnunciar } from "./anuncios";

const FALHOU = "Não foi possível confirmar o novo nome.";
const LONGO = `O nome passou do limite de ${MAXIMO_DO_NOME} caracteres.`;
const DITO = { confirmada: "Conversa renomeada.", falhou: FALHOU, longo: LONGO };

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
 *
 * O texto sob o campo só o descreve. Quem o diz é `anunciar`, uma vez por acontecimento: esta linha entra
 * na página outra vez quando a conversa muda de grupo ou o menu reabre, e um alerta nela se repetiria.
 */
export function Renomear({ ref, conversa, edicao, aoMudarOFoco }: Props) {
  const edicoes = useEdicoes();
  const anunciar = useAnunciar();
  const form = useRef<HTMLFormElement>(null);
  const idDoAviso = useId();
  const { texto, fase } = edicao;
  const atual = tituloLegivel(conversa.titulo);
  const gravando = fase === "gravando";
  const passou = excessoDoNome(edicao, atual);
  const aviso = passou !== null ? LONGO : fase === "falhou" ? FALHOU : null;

  async function gravar() {
    const desfecho = await edicoes.gravar(conversa.id, atual);
    if (desfecho !== "nada") anunciar(DITO[desfecho]);
  }

  function escrever(novo: string) {
    if (passou === null && excessoDoNome({ ...edicao, texto: novo }, atual) !== null) anunciar(LONGO);
    edicoes.escrever(conversa.id, novo);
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
        onChange={(evento) => escrever(evento.target.value)}
        onBlur={({ target }) => {
          // Ainda é o elemento ativo: quem perdeu o foco foi a janela, e a pessoa volta ao campo como o
          // deixou. Inerte ou fora da tela: foi a linha que saiu daqui, e não a pessoa. Quando a janela muda
          // de largura, o navegador tira o foco do campo que sumiu antes de a barra ficar inerte.
          const saiuALinha = target.closest("[inert]") !== null || target.checkVisibility?.() === false;
          if (fase === "escrevendo" && document.activeElement !== target && !saiuALinha) void gravar();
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
            {/* A contagem fica fora da descrição, que não muda a cada tecla. */}
            <span id={idDoAviso}>{aviso}</span>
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
