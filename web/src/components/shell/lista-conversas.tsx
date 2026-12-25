"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { Botao } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { useConversas } from "@/lib/api/conversas";
import type { ConversaResumo } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import { cx } from "@/lib/cx";
import { ROTULO_DO_GRUPO, agruparPorData } from "@/lib/datas";
import { useHoje } from "@/lib/hooks/use-hoje";
import { transicao } from "@/lib/motion";

const LARGURAS = ["w-40", "w-32", "w-44", "w-28", "w-36", "w-40", "w-24"];

export function ListaCarregando() {
  return (
    <div role="status" aria-label="Carregando conversas" className="flex flex-col gap-px pt-1">
      <Esqueleto className="mx-2 my-2 h-3 w-10" />
      {LARGURAS.map((largura, i) => (
        <div key={i} className="flex h-8 items-center px-2">
          <Esqueleto className={cx("h-3", largura)} />
        </div>
      ))}
    </div>
  );
}

interface Props {
  /** Texto da busca. Filtra pelo título o que já foi carregado. */
  filtro: string;
  /** A pessoa escolheu uma conversa nesta aba. Vem antes de a navegação começar. */
  aoNavegar: (caminho: string) => void;
}

export function ListaConversas({ filtro, aoNavegar }: Props) {
  const conversas = useConversas();
  const { id: idAberto } = useParams<{ id?: string }>();
  const hoje = useHoje();

  if (conversas.isPending || hoje === null) return <ListaCarregando />;

  if (conversas.isError) {
    return (
      <div role="alert" className="flex flex-col items-start gap-3 px-2 py-4">
        <p className="text-sm text-fg-muted">Não foi possível carregar as conversas.</p>
        <Botao tamanho="sm" onClick={() => conversas.refetch()}>
          Tentar de novo
        </Botao>
      </div>
    );
  }

  const termo = filtro.trim().toLocaleLowerCase("pt-BR");
  const itens = conversas.data.pages
    .flatMap((pagina) => pagina.itens)
    .filter((c) => !termo || textoLegivel(c.titulo).toLocaleLowerCase("pt-BR").includes(termo));

  if (itens.length === 0) {
    return (
      <p className="px-2 py-4 text-sm text-fg-subtle">
        {termo ? "Nenhuma conversa com esse título." : "Suas conversas aparecem aqui."}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-4 pt-1">
      {agruparPorData(itens, new Date(hoje)).map(({ grupo, itens: doGrupo }) => (
        <m.section
          key={grupo}
          layout="position"
          transition={transicao.layout}
          aria-labelledby={`grupo-${grupo}`}
        >
          <h3 id={`grupo-${grupo}`} className="flex h-7 items-center px-2 text-xs font-medium text-fg-subtle">
            {ROTULO_DO_GRUPO[grupo]}
          </h3>
          <ul className="flex flex-col gap-px">
            <AnimatePresence initial={false}>
              {doGrupo.map((conversa) => (
                <ItemConversa
                  key={conversa.id}
                  conversa={conversa}
                  aberta={conversa.id === idAberto}
                  aoNavegar={aoNavegar}
                />
              ))}
            </AnimatePresence>
          </ul>
        </m.section>
      ))}

      {conversas.hasNextPage ? (
        <Botao
          variante="quieto"
          tamanho="sm"
          className="self-start"
          disabled={conversas.isFetchingNextPage}
          onClick={() => conversas.fetchNextPage()}
        >
          {conversas.isFetchingNextPage ? "Carregando…" : "Mostrar mais antigas"}
        </Botao>
      ) : null}
    </div>
  );
}

function ItemConversa({
  conversa,
  aberta,
  aoNavegar,
}: {
  conversa: ConversaResumo;
  aberta: boolean;
  aoNavegar: Props["aoNavegar"];
}) {
  const provisorio = conversa.titulo_origem === "provisorio";
  const titulo = textoLegivel(conversa.titulo);
  const caminho = `/conversas/${conversa.id}` as const;
  return (
    <m.li
      layout="position"
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: 1, height: "auto" }}
      exit={{ opacity: 0, height: 0 }}
      transition={transicao.layout}
      className="relative overflow-hidden"
    >
      <Link
        href={caminho}
        aria-current={aberta ? "page" : undefined}
        onNavigate={() => aoNavegar(caminho)}
        className={cx(
          "flex h-8 items-center rounded-sm px-2 text-sm -outline-offset-2 transition-colors pointer-coarse:h-10",
          aberta ? "bg-active text-fg-strong" : "hover:bg-hover hover:text-fg",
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
    </m.li>
  );
}
