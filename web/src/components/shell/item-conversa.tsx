"use client";

import Link from "next/link";
import { AnimatePresence, useIsPresent } from "motion/react";
import * as m from "motion/react-m";
import { useLayoutEffect, useRef } from "react";
import { flushSync } from "react-dom";
import {
  IconeArquivar,
  IconeDesarquivar,
  IconeExcluir,
  IconeOpcoes,
  IconeRenomear,
} from "@/components/ui/icones";
import { Menu } from "@/components/ui/menu";
import type { ConversaResumo } from "@/lib/api/tipos";
import { tituloLegivel } from "@/lib/chat/cpf";
import { useEdicaoDa, useEdicoes, useOcupada } from "@/lib/chat/provedor";
import { cx } from "@/lib/cx";
import { focar } from "@/lib/foco";
import { transicao } from "@/lib/motion";
import { mostrarOFoco } from "./linhas";
import { Renomear } from "./renomear";
import { useArquivar } from "./saida-da-lista";

interface Props {
  conversa: ConversaResumo;
  aberta: boolean;
  aoNavegar: (caminho: string) => void;
  aoExcluir: (conversa: ConversaResumo) => void;
}

/** Uma conversa na lista: o link, o menu de opções dela e, ao renomear, o campo no lugar dos dois. */
export function ItemConversa({ conversa, aberta, aoNavegar, aoExcluir }: Props) {
  const naLista = useIsPresent();
  const arquivar = useArquivar();
  const edicoes = useEdicoes();
  const edicao = useEdicaoDa(conversa.id);
  const ocupada = useOcupada(conversa.id);
  const linha = useRef<HTMLLIElement>(null);
  const link = useRef<HTMLAnchorElement>(null);
  const opcoes = useRef<HTMLButtonElement>(null);
  const campo = useRef<HTMLInputElement>(null);
  const focoNaEdicao = useRef(false);
  const provisorio = conversa.titulo_origem === "provisorio";
  const titulo = tituloLegivel(conversa.titulo);
  const caminho = `/conversas/${conversa.id}` as const;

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
      ref={linha}
      data-conversa={conversa.id}
      layout="position"
      // Quem está saindo da lista ainda aparece por um instante, e já não responde.
      inert={!naLista}
      aria-busy={ocupada}
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: 1, height: "auto" }}
      exit={{ opacity: 0, height: 0 }}
      transition={transicao.layout}
      onAnimationComplete={() => mostrarOFoco(linha.current)}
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
              "flex h-8 items-center rounded-sm pl-2 text-sm -outline-offset-2 transition-[color,background-color,opacity] group-aria-busy/linha:opacity-50 pointer-coarse:h-10 pointer-coarse:pr-10",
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
                ref={opcoes}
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
            acoes={[
              { rotulo: "Renomear", icone: <IconeRenomear />, aoEscolher: renomear },
              {
                rotulo: conversa.arquivada ? "Desarquivar" : "Arquivar",
                icone: conversa.arquivada ? <IconeDesarquivar /> : <IconeArquivar />,
                aoEscolher: ({ peloTeclado }) => {
                  // A linha espera a resposta no lugar, e a pessoa também.
                  focar(opcoes.current, peloTeclado);
                  void arquivar(conversa, conversa.arquivada ? "desarquivar" : "arquivar", peloTeclado);
                },
              },
              {
                rotulo: "Excluir",
                icone: <IconeExcluir />,
                perigo: true,
                aoEscolher: () => aoExcluir(conversa),
              },
            ]}
          />
        </>
      )}
    </m.li>
  );
}
