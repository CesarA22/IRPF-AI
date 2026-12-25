"use client";

import { useParams } from "next/navigation";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useState } from "react";
import { Botao } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { useConversas } from "@/lib/api/conversas";
import { textoLegivel } from "@/lib/chat/cpf";
import { cx } from "@/lib/cx";
import { ROTULO_DO_GRUPO, agruparPorData } from "@/lib/datas";
import { useHoje } from "@/lib/hooks/use-hoje";
import { transicao } from "@/lib/motion";
import { ItemConversa } from "./item-conversa";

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
  const termo = filtro.trim().toLocaleLowerCase("pt-BR");
  /** O que foi renomeado nesta busca segue na lista até ela mudar, mesmo que o nome novo não tenha o termo. */
  const [busca, setBusca] = useState<{ termo: string; renomeadas: string[] }>({ termo, renomeadas: [] });
  if (busca.termo !== termo) setBusca({ termo, renomeadas: [] });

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

  const itens = conversas.data.pages
    .flatMap((pagina) => pagina.itens)
    .filter(
      ({ id, titulo }) =>
        textoLegivel(titulo).toLocaleLowerCase("pt-BR").includes(termo) || busca.renomeadas.includes(id),
    );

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
                  aoRenomear={() => setBusca({ termo, renomeadas: [...busca.renomeadas, conversa.id] })}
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
