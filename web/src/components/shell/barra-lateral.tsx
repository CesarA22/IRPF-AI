"use client";

import * as m from "motion/react-m";
import Link from "next/link";
import { useRef, useState } from "react";
import { flushSync } from "react-dom";
import { BotaoIcone } from "@/components/ui/botao";
import {
  IconeArquivar,
  IconeBarraLateral,
  IconeBusca,
  IconeFechar,
  IconeNovaConversa,
  IconeVoltar,
} from "@/components/ui/icones";
import { Marca } from "@/components/ui/marca";
import { Teclas } from "@/components/ui/tecla";
import type { ConversaResumo } from "@/lib/api/tipos";
import { cx } from "@/lib/cx";
import { transicao } from "@/lib/motion";
import { AvisosDeSaida } from "./aviso-de-saida";
import { Conta } from "./conta";
import { useShell } from "./contexto";
import { ListaConversas } from "./lista-conversas";

const LINHA =
  "flex h-8 w-full items-center gap-2 rounded-sm px-2 text-sm text-fg-muted transition-colors hover:bg-hover hover:text-fg pointer-coarse:h-10";

interface Props {
  /** Estado do campo de busca, controlado pelo Shell por causa do atalho Ctrl+K. */
  busca: { aberta: boolean; aoMudar: (aberta: boolean) => void };
  /** Qual das duas listas está à vista. É do Shell: a barra e a gaveta mostram a mesma. */
  vista: { arquivadas: boolean; aoMudar: (arquivadas: boolean) => void };
  /** Esta barra está à vista. Os avisos com o desfazer aparecem em uma só, a que a pessoa está vendo. */
  visivel: boolean;
  /** Na barra fixa do desktop, mostra o botão de recolher. */
  recolhivel?: boolean;
  /** A gaveta está fechando. A lista já não responde, e quem fala por ela é a região de avisos do app. */
  saindo?: boolean;
  /** A pessoa escolheu um destino nesta aba. Vem antes de a navegação começar. */
  aoNavegar: (caminho: string) => void;
  /** A pessoa quer excluir a conversa. */
  aoExcluir: (conversa: ConversaResumo) => void;
  aoFechar?: () => void;
}

export function BarraLateral({
  busca,
  vista,
  visivel,
  recolhivel = false,
  saindo = false,
  aoNavegar,
  aoExcluir,
  aoFechar,
}: Props) {
  const { alternarLateral } = useShell();
  const [filtro, setFiltro] = useState("");
  const { arquivadas } = vista;
  // Só a lista que entra no lugar da outra se move. A primeira vem no HTML do servidor, onde a CSP barra
  // o `style` que a animação escreveria.
  const [entrada, setEntrada] = useState({ arquivadas, trocou: false });
  if (entrada.arquivadas !== arquivadas) setEntrada({ arquivadas, trocou: true });
  const movimento = entrada.trocou
    ? { initial: { opacity: 0, x: arquivadas ? 8 : -8 }, animate: { opacity: 1, x: 0 } }
    : null;
  const lista = useRef<HTMLElement>(null);
  const abrirArquivadas = useRef<HTMLButtonElement>(null);

  function trocarDeLista(paraArquivadas: boolean) {
    // O destino do foco precisa estar na página, já com o nome novo.
    flushSync(() => vista.aoMudar(paraArquivadas));
    (paraArquivadas ? lista.current : abrirArquivadas.current)?.focus();
  }

  function fecharBusca() {
    setFiltro("");
    busca.aoMudar(false);
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-12 shrink-0 items-center justify-between pr-2 pl-4">
        <Link
          href="/"
          onNavigate={() => aoNavegar("/")}
          aria-label="IRPF AI, nova conversa"
          className="rounded-sm"
        >
          <Marca />
        </Link>
        {recolhivel ? (
          <BotaoIcone rotulo="Recolher barra lateral" onClick={alternarLateral}>
            <IconeBarraLateral />
          </BotaoIcone>
        ) : null}
        {aoFechar ? (
          <BotaoIcone rotulo="Fechar menu" onClick={aoFechar}>
            <IconeFechar />
          </BotaoIcone>
        ) : null}
      </div>

      <div className="flex shrink-0 flex-col gap-px px-2 pt-1 pb-3">
        <Link href="/" onNavigate={() => aoNavegar("/")} className={LINHA}>
          <IconeNovaConversa className="shrink-0 text-fg-subtle" />
          <span className="flex-1">Nova conversa</span>
          <Teclas teclas={["Ctrl", "Shift", "O"]} />
        </Link>
        {busca.aberta ? (
          <div className="flex h-8 items-center gap-2 rounded-sm border border-line-strong bg-canvas px-2 focus-within:border-focus pointer-coarse:h-10">
            <IconeBusca className="shrink-0 text-fg-subtle" />
            <input
              autoFocus
              type="search"
              value={filtro}
              onChange={(evento) => setFiltro(evento.target.value)}
              onKeyDown={(evento) => {
                if (evento.key === "Escape") fecharBusca();
              }}
              aria-label="Buscar conversas pelo título"
              placeholder="Buscar pelo título"
              className="min-w-0 flex-1 bg-transparent text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-none pointer-coarse:text-lg [&::-webkit-search-cancel-button]:hidden"
            />
            <Teclas teclas={["Esc"]} />
          </div>
        ) : (
          <button type="button" onClick={() => busca.aoMudar(true)} className={LINHA}>
            <IconeBusca className="shrink-0 text-fg-subtle" />
            <span className="flex-1 text-left">Buscar</span>
            <Teclas teclas={["Ctrl", "K"]} />
          </button>
        )}
      </div>

      <div className="@container flex min-h-0 flex-1 flex-col">
        <nav
          ref={lista}
          data-lista
          aria-label={arquivadas ? "Conversas arquivadas" : "Conversas"}
          tabIndex={-1}
          inert={saindo}
          className="flex min-h-0 flex-1 flex-col -outline-offset-2"
        >
          <m.div
            key={arquivadas ? "arquivadas" : "principal"}
            data-rola
            {...movimento}
            transition={transicao.base}
            className="relative min-h-0 flex-1 overflow-y-auto px-2 pb-3"
          >
            {arquivadas ? (
              <div className="flex items-center pb-1">
                <BotaoIcone
                  rotulo="Voltar para as conversas"
                  onClick={() => trocarDeLista(false)}
                  // No toque o botão cresce, e a seta e o título continuam alinhados com as linhas acima.
                  className="pointer-coarse:-mx-1"
                >
                  <IconeVoltar />
                </BotaoIcone>
                <h2 className="text-sm font-medium text-fg-strong">Arquivadas</h2>
              </div>
            ) : null}
            <ListaConversas
              arquivadas={arquivadas}
              filtro={busca.aberta ? filtro : ""}
              aoNavegar={aoNavegar}
              aoExcluir={aoExcluir}
            />
          </m.div>
        </nav>
        {visivel ? <AvisosDeSaida /> : null}
      </div>
      <Conta>
        <div className="px-2 pt-2 short:pt-0 short:pr-0">
          <button
            ref={abrirArquivadas}
            type="button"
            aria-pressed={arquivadas}
            // O segundo clique de um duplo não desfaz o primeiro.
            onClick={({ detail }) => detail < 2 && trocarDeLista(!arquivadas)}
            className={cx(LINHA, arquivadas && "bg-active text-fg-strong")}
          >
            <IconeArquivar className="shrink-0 text-fg-subtle" />
            Arquivadas
          </button>
        </div>
      </Conta>
    </div>
  );
}
