"use client";

import { Dialog } from "radix-ui";
import { memo, type MouseEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { BotaoIcone } from "@/components/ui/botao";
import { IconeFechar } from "@/components/ui/icones";
import { Selo } from "@/components/ui/selo";
import type { Citacao } from "@/lib/api/tipos";
import { cx } from "@/lib/cx";
import { focarNoDialogo } from "@/lib/foco";
import { useMedia } from "@/lib/hooks/use-media";
import { descreverFonte } from "./fonte";
import { rotuloDoLabel } from "./rotulos";
import { TextoComCodigos } from "./texto-com-codigos";

/** Acima disto o texto passa com folga das seis linhas do recorte. */
const TEXTO_LONGO = 400;

/**
 * O trecho citado ou a descrição do nó, com as linhas do original e o recuo delas, que diz de qual item
 * um subitem é. Um dispositivo legal passa de três mil caracteres: o longo abre recortado, para as outras
 * fontes continuarem à vista.
 */
function TextoDaFonte({ texto }: { texto: string }) {
  const [inteiro, setInteiro] = useState(false);
  const longo = texto.length > TEXTO_LONGO;

  function alternar({ currentTarget }: MouseEvent<HTMLButtonElement>) {
    flushSync(() => setInteiro(!inteiro));
    // O botão fica no fim do texto. Recolhido, o texto sobe, e a lista pararia fontes adiante.
    if (inteiro) currentTarget.closest("li")?.scrollIntoView({ block: "nearest" });
  }

  return (
    <>
      <p
        className={cx(
          "mt-1.5 text-sm wrap-anywhere whitespace-pre-wrap text-fg-muted",
          longo && !inteiro && "line-clamp-6",
        )}
      >
        {texto}
      </p>
      {longo ? (
        <button
          type="button"
          aria-expanded={inteiro}
          onClick={alternar}
          className="mt-1 rounded-xs text-xs text-accent underline-offset-2 hover:text-accent-strong hover:underline pointer-coarse:min-h-10"
        >
          {inteiro ? "Recolher o texto" : "Ver o texto inteiro"}
        </button>
      ) : null}
    </>
  );
}

interface PropsDaFonte {
  numero: number;
  citacao: Citacao;
  emFoco: boolean;
}

/**
 * Uma fonte da lista. O painel é desenhado junto com a tela, mesmo fechado, e uma resposta pode ter
 * dezenas de fontes: cada uma só é redesenhada quando ela muda.
 */
const Fonte = memo(function Fonte({ numero, citacao, emFoco }: PropsDaFonte) {
  const item = useRef<HTMLLIElement>(null);
  const { titulo, chave, mono, descricao, propriedades } = descreverFonte(citacao);

  useEffect(() => {
    if (emFoco) item.current?.scrollIntoView({ block: "nearest" });
  }, [emFoco]);

  return (
    <li
      ref={item}
      aria-current={emFoco ? "true" : undefined}
      className={cx(
        "relative grid scroll-my-2 grid-cols-[1.5rem_minmax(0,1fr)] gap-x-2 px-4 py-3 transition-colors duration-200",
        emFoco && "bg-accent-bg/50",
      )}
    >
      {emFoco ? <span aria-hidden className="absolute inset-y-0 left-0 w-0.5 bg-accent" /> : null}
      <span
        aria-label={`Fonte ${numero}`}
        className={cx(
          "mt-px inline-flex h-4.5 min-w-4.5 items-center justify-center justify-self-start rounded-xs px-1 font-mono text-2xs font-medium",
          emFoco ? "bg-accent text-canvas" : "bg-accent-bg text-accent",
        )}
      >
        {numero}
      </span>
      <div className="min-w-0">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-fg-subtle">{rotuloDoLabel(citacao.label)}</span>
          {citacao.status ? (
            <Selo tom={citacao.status === "proposto" ? "aviso" : "neutro"}>{citacao.status}</Selo>
          ) : null}
        </div>
        <h3 className={cx("mt-0.5 text-sm font-medium wrap-anywhere text-fg", mono && "font-mono")}>
          {mono ? titulo : <TextoComCodigos texto={titulo} />}
        </h3>
        {chave ? <p className="font-mono text-xs wrap-anywhere text-fg-subtle">{chave}</p> : null}
        {descricao ? <TextoDaFonte texto={descricao} /> : null}
        {propriedades.length > 0 ? (
          <dl className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-xs">
            {/* Quebra entre palavras e, se um código não couber, onde der: nunca no meio de uma palavra à toa. */}
            {propriedades.map(({ nome, rotulo, valor, forma }) => (
              <div key={nome} className={cx("flex min-w-0 gap-1.5", forma === "prosa" && "basis-full")}>
                <dt className="shrink-0 text-fg-subtle">{rotulo}</dt>
                {forma === "codigo" ? (
                  <dd className="min-w-0 font-mono wrap-anywhere text-fg-muted">{valor}</dd>
                ) : (
                  <dd className="min-w-0 wrap-anywhere text-fg-muted">
                    <TextoComCodigos texto={valor} />
                  </dd>
                )}
              </div>
            ))}
          </dl>
        ) : null}
      </div>
    </li>
  );
});

function ConteudoDoPainel({
  citacoes,
  refEmFoco,
  aoFechar,
  titulo,
}: {
  citacoes: readonly Citacao[];
  refEmFoco: string | null;
  aoFechar: () => void;
  titulo: ReactNode;
}) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-line-subtle pr-2 pl-4">
        {titulo}
        <BotaoIcone rotulo="Fechar fontes" onClick={aoFechar}>
          <IconeFechar />
        </BotaoIcone>
      </div>
      {/* Focável: a lista rola e nem sempre tem controle dentro, então o teclado precisa alcançá-la. */}
      <ol
        tabIndex={0}
        aria-label="Fontes citadas"
        className="relative min-h-0 flex-1 divide-y divide-line-subtle overflow-y-auto -outline-offset-2"
      >
        {citacoes.map((citacao, i) => (
          <Fonte key={citacao.ref} numero={i + 1} citacao={citacao} emFoco={citacao.ref === refEmFoco} />
        ))}
      </ol>
    </div>
  );
}

interface Props {
  aberto: boolean;
  citacoes: readonly Citacao[];
  refEmFoco: string | null;
  aoFechar: () => void;
}

const TITULO = "text-base font-semibold text-fg-strong";

/**
 * Fontes de uma resposta. Em tela larga é um painel fixo ao lado da conversa, que continua
 * legível; em tela estreita vira uma folha sobre a conversa.
 */
export function PainelFontes({ aberto, citacoes, refEmFoco, aoFechar }: Props) {
  const telaLarga = useMedia("(min-width: 80rem)", true);
  const contagem = (
    <span className="ml-1.5 font-mono text-sm font-normal text-fg-subtle">{citacoes.length}</span>
  );

  return (
    <>
      <aside
        aria-label="Fontes da resposta"
        inert={!aberto}
        className={cx(
          "relative hidden shrink-0 overflow-hidden transition-[width,visibility] duration-250 xl:block",
          aberto ? "w-90" : "invisible w-0",
        )}
      >
        <div className="h-full w-90 border-l border-line-subtle">
          <ConteudoDoPainel
            citacoes={citacoes}
            refEmFoco={refEmFoco}
            aoFechar={aoFechar}
            titulo={
              <h2 className={TITULO}>
                Fontes
                {contagem}
              </h2>
            }
          />
        </div>
      </aside>

      <Dialog.Root open={aberto && !telaLarga} onOpenChange={(abrir) => !abrir && aoFechar()}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-scrim data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in" />
          <Dialog.Content
            aria-describedby={undefined}
            tabIndex={-1}
            onOpenAutoFocus={focarNoDialogo}
            className="fixed inset-y-0 right-0 z-50 w-[min(24rem,100vw)] border-l border-line-subtle bg-canvas shadow-overlay outline-none data-[state=closed]:animate-sheet-out data-[state=open]:animate-sheet-in"
          >
            <ConteudoDoPainel
              citacoes={citacoes}
              refEmFoco={refEmFoco}
              aoFechar={aoFechar}
              titulo={
                <Dialog.Title className={TITULO}>
                  Fontes
                  {contagem}
                </Dialog.Title>
              }
            />
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
