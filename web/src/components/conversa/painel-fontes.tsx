"use client";

import { Dialog } from "radix-ui";
import { type ReactNode, useEffect, useRef } from "react";
import { BotaoIcone } from "@/components/ui/botao";
import { IconeFechar } from "@/components/ui/icones";
import { Selo } from "@/components/ui/selo";
import type { Citacao, ValorJson } from "@/lib/api/tipos";
import { cx } from "@/lib/cx";
import { focarNoDialogo } from "@/lib/foco";
import { useMedia } from "@/lib/hooks/use-media";
import { chaveDaRef, rotuloDoLabel } from "./rotulos";

const MAX_PROPS = 5;
/** Já aparecem no título da fonte, então não se repetem na lista de propriedades. */
const PROPS_OCULTAS = new Set(["nome", "codigo", "id", "ferramenta"]);

function propriedades(props: Record<string, ValorJson>): [string, string][] {
  return Object.entries(props)
    .filter(([nome, valor]) => !PROPS_OCULTAS.has(nome) && valor !== null && typeof valor !== "object")
    .slice(0, MAX_PROPS)
    .map(([nome, valor]) => [nome.replaceAll("_", " "), String(valor)]);
}

/** Título da fonte: o nome do nó; consulta ao grafo não tem nome, mostra a ferramenta. */
function tituloDaFonte(citacao: Citacao): { titulo: string; chave: string | null; mono: boolean } {
  const chave = chaveDaRef(citacao.ref);
  if (typeof citacao.props.nome === "string") return { titulo: citacao.props.nome, chave, mono: false };
  if (typeof citacao.props.ferramenta === "string") {
    return { titulo: citacao.props.ferramenta, chave: null, mono: true };
  }
  return { titulo: chave, chave: null, mono: true };
}

function Fonte({ numero, citacao, emFoco }: { numero: number; citacao: Citacao; emFoco: boolean }) {
  const item = useRef<HTMLLIElement>(null);
  const { titulo, chave, mono } = tituloDaFonte(citacao);
  const props = propriedades(citacao.props);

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
        <h3 className={cx("mt-0.5 text-sm font-medium break-words text-fg", mono && "font-mono")}>
          {titulo}
        </h3>
        {chave ? <p className="font-mono text-xs break-all text-fg-subtle">{chave}</p> : null}
        {citacao.texto ? <p className="mt-1.5 text-sm text-fg-muted">{citacao.texto}</p> : null}
        {props.length > 0 || citacao.origem ? (
          <dl className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-xs">
            {props.map(([nomeDaProp, valor]) => (
              <div key={nomeDaProp} className="flex gap-1.5">
                <dt className="text-fg-subtle">{nomeDaProp}</dt>
                <dd className="font-mono break-all text-fg-muted">{valor}</dd>
              </div>
            ))}
            {citacao.origem ? (
              <div className="flex gap-1.5">
                <dt className="text-fg-subtle">origem</dt>
                <dd className="font-mono text-fg-muted">{citacao.origem}</dd>
              </div>
            ) : null}
          </dl>
        ) : null}
      </div>
    </li>
  );
}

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
      {/* Focável: a lista rola e não tem controle dentro, então o teclado precisa alcançá-la. */}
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
