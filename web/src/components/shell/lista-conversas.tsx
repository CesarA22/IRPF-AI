"use client";

import { useParams } from "next/navigation";
import { AnimatePresence, useIsPresent } from "motion/react";
import * as m from "motion/react-m";
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Botao } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { chaves, useConversas, useMaisAntigas } from "@/lib/api/conversas";
import type { ConversaResumo } from "@/lib/api/tipos";
import { tituloLegivel } from "@/lib/chat/cpf";
import { useAvisosDeSaida, useConversasEmEdicao, useExcluidas } from "@/lib/chat/provedor";
import { cx } from "@/lib/cx";
import { ROTULO_DO_GRUPO, agruparPorData, type GrupoDeData } from "@/lib/datas";
import { useHoje } from "@/lib/hooks/use-hoje";
import { transicao } from "@/lib/motion";
import { useAnunciar } from "./anuncios";
import { ItemConversa } from "./item-conversa";
import { acompanharOFoco, mostrarOFoco } from "./linhas";

const FALHOU = "Não foi possível carregar as mais antigas.";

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

/** As conversas de uma data. Entra e sai da lista como elas. */
function Grupo({ grupo, children }: { grupo: GrupoDeData; children: ReactNode }) {
  const naLista = useIsPresent();
  const elemento = useRef<HTMLElement>(null);
  return (
    <m.section
      ref={elemento}
      layout="position"
      inert={!naLista}
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: 1, height: "auto" }}
      exit={{ opacity: 0, height: 0 }}
      transition={transicao.layout}
      onAnimationComplete={() => mostrarOFoco(elemento.current)}
      aria-labelledby={`grupo-${grupo}`}
      className="relative overflow-hidden"
    >
      <h3 id={`grupo-${grupo}`} className="flex h-7 items-center px-2 text-xs font-medium text-fg-subtle">
        {ROTULO_DO_GRUPO[grupo]}
      </h3>
      {/* O vão até o grupo seguinte é deste: some com ele, no mesmo movimento. */}
      <ul className="flex flex-col gap-px pb-4">
        <AnimatePresence initial={false}>{children}</AnimatePresence>
      </ul>
    </m.section>
  );
}

interface Props {
  /** A lista das arquivadas, e não a principal. */
  arquivadas: boolean;
  /** Texto da busca. Filtra pelo título o que já foi carregado. */
  filtro: string;
  /** A pessoa escolheu uma conversa nesta aba. Vem antes de a navegação começar. */
  aoNavegar: (caminho: string) => void;
  /** A pessoa quer excluir a conversa. */
  aoExcluir: (conversa: ConversaResumo) => void;
}

export function ListaConversas({ arquivadas, filtro, aoNavegar, aoExcluir }: Props) {
  const conversas = useConversas({ arquivadas });
  const anunciar = useAnunciar();
  const maisAntigas = useMaisAntigas(chaves.lista(arquivadas), conversas, () => anunciar(FALHOU));
  const idDaFalha = useId();
  const excluidas = useExcluidas();
  // A conversa que sai ou volta muda a lista e o aviso no mesmo desenho: o foco passa de um para o outro.
  useAvisosDeSaida();
  const { id: idAberto } = useParams<{ id?: string }>();
  const hoje = useHoje();
  const termo = filtro.trim().toLocaleLowerCase("pt-BR");
  const emEdicao = useConversasEmEdicao();
  /**
   * O nome em edição fica à vista em qualquer busca, para o que a API não confirmou não sumir. Depois,
   * a conversa segue na lista até a busca mudar, mesmo que o nome novo não tenha o termo.
   */
  const [busca, setBusca] = useState({ termo, editadas: emEdicao });
  if (busca.termo !== termo) setBusca({ termo, editadas: emEdicao });
  else if (!emEdicao.every((id) => busca.editadas.includes(id)))
    setBusca({ termo, editadas: [...busca.editadas, ...emEdicao] });

  const lista = useRef<HTMLDivElement>(null);
  // A cada desenho, e não só quando entra uma linha: a conversa que volta ao grupo com a animação no meio
  // retoma a linha que estava saindo.
  useLayoutEffect(() => {
    if (lista.current) acompanharOFoco(lista.current);
  });

  if (conversas.isPending || hoje === null) return <ListaCarregando />;

  // A releitura que falha não tira da tela a lista que já foi lida, nem o nome em edição que há nela.
  if (conversas.data === undefined) {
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
    .filter(({ id }) => !excluidas.has(id))
    .filter(
      ({ id, titulo }) =>
        tituloLegivel(titulo).toLocaleLowerCase("pt-BR").includes(termo) || busca.editadas.includes(id),
    );

  if (itens.length === 0) {
    const vazia = arquivadas
      ? "As conversas que você arquivar aparecem aqui."
      : "Suas conversas aparecem aqui.";
    return (
      <p className="px-2 py-4 text-sm text-fg-subtle">
        {termo ? "Nenhuma conversa com esse título." : vazia}
      </p>
    );
  }

  return (
    <div ref={lista} className="flex flex-col pt-1">
      <AnimatePresence initial={false}>
        {agruparPorData(itens, new Date(hoje)).map(({ grupo, itens: doGrupo }) => (
          <Grupo key={grupo} grupo={grupo}>
            {doGrupo.map((conversa) => (
              <ItemConversa
                key={conversa.id}
                conversa={conversa}
                aberta={conversa.id === idAberto}
                aoNavegar={aoNavegar}
                aoExcluir={aoExcluir}
              />
            ))}
          </Grupo>
        ))}
      </AnimatePresence>

      {conversas.hasNextPage ? (
        <div className="flex flex-col items-start gap-1">
          {maisAntigas.falhou ? (
            <p id={idDaFalha} className="px-2 text-sm text-danger">
              {FALHOU}
            </p>
          ) : null}
          <Botao
            aria-describedby={maisAntigas.falhou ? idDaFalha : undefined}
            variante="quieto"
            tamanho="sm"
            disabled={maisAntigas.pedindo}
            onClick={maisAntigas.pedir}
          >
            {maisAntigas.pedindo ? "Carregando…" : "Mostrar mais antigas"}
          </Botao>
        </div>
      ) : null}
    </div>
  );
}
