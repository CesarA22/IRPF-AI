"use client";

import Link from "next/link";
import { AnimatePresence, useIsPresent } from "motion/react";
import * as m from "motion/react-m";
import { useLayoutEffect, useRef } from "react";
import { flushSync } from "react-dom";
import { IconeOpcoes, IconeRenomear } from "@/components/ui/icones";
import { Menu } from "@/components/ui/menu";
import type { ConversaResumo } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import { useEdicaoDa, useEdicoes } from "@/lib/chat/provedor";
import { cx } from "@/lib/cx";
import { transicao } from "@/lib/motion";
import { Renomear } from "./renomear";

interface Props {
  conversa: ConversaResumo;
  aberta: boolean;
  aoNavegar: (caminho: string) => void;
}

/** Uma conversa na lista: o link, o menu de opções dela e, ao renomear, o campo no lugar dos dois. */
export function ItemConversa({ conversa, aberta, aoNavegar }: Props) {
  const naLista = useIsPresent();
  const edicoes = useEdicoes();
  const edicao = useEdicaoDa(conversa.id);
  const link = useRef<HTMLAnchorElement>(null);
  const campo = useRef<HTMLInputElement>(null);
  const focoNaEdicao = useRef(false);
  const provisorio = conversa.titulo_origem === "provisorio";
  const titulo = textoLegivel(conversa.titulo);
  const caminho = `/conversas/${conversa.id}` as const;

  // A conversa mudou de grupo: a linha de antes está saindo, e quem estava nela continua nesta, no mesmo
  // ponto do nome que escrevia.
  useLayoutEffect(() => {
    const deAntes = document.activeElement;
    if (!deAntes?.closest(`[data-conversa="${conversa.id}"]`)?.closest("[inert]")) return;
    (campo.current ?? link.current)?.focus();
    if (deAntes instanceof HTMLInputElement)
      campo.current?.setSelectionRange(deAntes.selectionStart, deAntes.selectionEnd);
  }, [conversa.id]);

  // A edição saiu da tela com o foco nela: ele volta para a conversa. O navegador não avisa quando o
  // elemento com o foco some, e por isso quem lembra onde ele estava é a ref.
  const emEdicao = edicao !== null;
  useLayoutEffect(() => {
    if (emEdicao || !focoNaEdicao.current) return;
    focoNaEdicao.current = false;
    link.current?.focus();
  }, [emEdicao]);

  function renomear() {
    // O campo precisa estar na página para receber o foco.
    flushSync(() => edicoes.abrir(conversa.id, titulo));
    campo.current?.focus();
    campo.current?.select();
  }

  return (
    <m.li
      data-conversa={conversa.id}
      layout="position"
      // Quem está saindo da lista ainda aparece por um instante, e já não responde.
      inert={!naLista}
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: 1, height: "auto" }}
      exit={{ opacity: 0, height: 0 }}
      transition={transicao.layout}
      className="group/linha relative overflow-hidden"
    >
      {edicao ? (
        <Renomear
          ref={campo}
          conversa={conversa}
          edicao={edicao}
          aoMudarOFoco={(dentro) => (focoNaEdicao.current = dentro)}
        />
      ) : (
        <>
          <Link
            ref={link}
            href={caminho}
            aria-current={aberta ? "page" : undefined}
            onNavigate={() => aoNavegar(caminho)}
            className={cx(
              "flex h-8 items-center rounded-sm pl-2 text-sm -outline-offset-2 transition-colors pointer-coarse:h-10 pointer-coarse:pr-10",
              // O título só dá lugar ao botão de opções quando ele aparece.
              aberta
                ? "bg-active pr-8 text-fg-strong"
                : "pr-2 group-hover/linha:bg-hover group-hover/linha:pr-8 group-hover/linha:text-fg group-has-focus-visible/linha:pr-8 group-has-data-[state=open]/linha:bg-hover group-has-data-[state=open]/linha:pr-8",
              !aberta && (provisorio ? "text-fg-subtle" : "text-fg-muted"),
            )}
          >
            {/* O título troca com crossfade quando o automático substitui o provisório (#60). */}
            <AnimatePresence mode="popLayout" initial={false}>
              <m.span
                key={titulo}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={transicao.base}
                className="truncate"
              >
                {titulo}
              </m.span>
            </AnimatePresence>
          </Link>
          <Menu
            gatilho={
              <button
                type="button"
                aria-label={`Opções de ${titulo}`}
                className={cx(
                  "absolute inset-y-0 right-0 flex w-8 items-center justify-center rounded-sm text-fg-subtle -outline-offset-2 transition-colors hover:text-fg-strong data-[state=open]:text-fg-strong pointer-coarse:w-10",
                  !aberta &&
                    "opacity-0 group-hover/linha:opacity-100 group-has-focus-visible/linha:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100",
                )}
              >
                <IconeOpcoes />
              </button>
            }
            acoes={[{ rotulo: "Renomear", icone: <IconeRenomear />, aoEscolher: renomear }]}
          />
        </>
      )}
    </m.li>
  );
}
