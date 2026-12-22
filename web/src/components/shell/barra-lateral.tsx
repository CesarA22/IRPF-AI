"use client";

import Link from "next/link";
import { Suspense, useState } from "react";
import { BotaoIcone } from "@/components/ui/botao";
import {
  IconeBarraLateral,
  IconeBusca,
  IconeFechar,
  IconeNovaConversa,
  IconeSair,
} from "@/components/ui/icones";
import { Esqueleto } from "@/components/ui/esqueleto";
import { Marca } from "@/components/ui/marca";
import { Teclas } from "@/components/ui/tecla";
import { useSair, useSessao } from "@/lib/api/sessao";
import { useShell } from "./contexto";
import { ListaCarregando, ListaConversas } from "./lista-conversas";

const LINHA =
  "flex h-8 w-full items-center gap-2 rounded-sm px-2 text-sm text-fg-muted transition-colors hover:bg-hover hover:text-fg pointer-coarse:h-10";

interface Props {
  /** Estado do campo de busca, controlado pelo Shell por causa do atalho Ctrl+K. */
  busca: { aberta: boolean; aoMudar: (aberta: boolean) => void };
  /** Na barra fixa do desktop, mostra o botão de recolher. */
  recolhivel?: boolean;
  /** Na gaveta do celular: fecha a gaveta ao escolher um destino. */
  aoNavegar?: () => void;
  aoFechar?: () => void;
}

export function BarraLateral({ busca, recolhivel = false, aoNavegar, aoFechar }: Props) {
  const { alternarLateral } = useShell();
  const [filtro, setFiltro] = useState("");

  function fecharBusca() {
    setFiltro("");
    busca.aoMudar(false);
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-12 shrink-0 items-center justify-between pr-2 pl-4">
        <Link href="/" onClick={aoNavegar} aria-label="IRPF AI, nova conversa" className="rounded-sm">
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
        <Link href="/" onClick={aoNavegar} className={LINHA}>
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

      <nav aria-label="Conversas" className="relative min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {/* A lista lê o id da rota para marcar a conversa aberta; o Suspense deixa o resto
            do shell ser pré-renderizado. */}
        <Suspense fallback={<ListaCarregando />}>
          <ListaConversas filtro={busca.aberta ? filtro : ""} aoNavegar={aoNavegar} />
        </Suspense>
      </nav>

      <Conta />
    </div>
  );
}

function Conta() {
  const sessao = useSessao();
  const sair = useSair();
  const usuario = sessao.data?.usuario;

  return (
    <div className="flex h-12 shrink-0 items-center gap-2 border-t border-line-subtle pr-2 pl-4">
      {usuario ? (
        <>
          <span
            aria-hidden
            className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-bg text-xs font-medium text-accent-strong uppercase"
          >
            {usuario.slice(0, 1)}
          </span>
          <span className="min-w-0 flex-1 truncate text-sm text-fg-muted">{usuario}</span>
          <BotaoIcone rotulo="Sair" disabled={sair.isPending} onClick={() => sair.mutate()}>
            <IconeSair />
          </BotaoIcone>
        </>
      ) : (
        <>
          <Esqueleto className="size-6 rounded-full" />
          <Esqueleto className="h-3 w-24" />
        </>
      )}
    </div>
  );
}
