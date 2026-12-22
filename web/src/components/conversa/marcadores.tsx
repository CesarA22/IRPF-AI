"use client";

import { cx } from "@/lib/cx";
import { chaveDaRef, rotuloDoLabel } from "./rotulos";

const VISIVEIS = 3;

const MARCADOR =
  "inline-flex h-4.5 min-w-4.5 items-center justify-center rounded-xs px-1 font-mono text-2xs font-medium transition-colors pointer-coarse:h-6 pointer-coarse:min-w-6 pointer-coarse:text-xs";

export interface IndiceDeFontes {
  /** Posição (a partir de 1) de cada ref na lista de fontes da resposta. */
  numero: (ref: string) => number | null;
  label: (ref: string) => string;
}

interface Props {
  refs: readonly string[];
  indice: IndiceDeFontes;
  refEmFoco: string | null;
  aoAbrir: (ref: string) => void;
}

/** Marcadores numerados das fontes de uma afirmação. Cada um abre a fonte no painel. */
export function Marcadores({ refs, indice, refEmFoco, aoAbrir }: Props) {
  const conhecidas = refs.filter((ref) => indice.numero(ref) !== null);
  const visiveis = conhecidas.slice(0, VISIVEIS);
  const resto = conhecidas.length - visiveis.length;
  const primeiraDoResto = conhecidas[VISIVEIS];

  return (
    <span className="ml-1.5 inline-flex gap-1.5 align-[0.0625rem] whitespace-nowrap">
      {visiveis.map((ref) => (
        <button
          key={ref}
          type="button"
          onClick={() => aoAbrir(ref)}
          aria-label={`Fonte ${indice.numero(ref)}: ${rotuloDoLabel(indice.label(ref))} ${chaveDaRef(ref)}`}
          className={cx(
            MARCADOR,
            ref === refEmFoco
              ? "bg-accent text-canvas"
              : "bg-accent-bg text-accent hover:bg-accent-line hover:text-accent-strong",
          )}
        >
          {indice.numero(ref)}
        </button>
      ))}
      {resto > 0 && primeiraDoResto ? (
        <button
          type="button"
          onClick={() => aoAbrir(primeiraDoResto)}
          aria-label={`Mais ${resto} ${resto === 1 ? "fonte" : "fontes"}`}
          className={cx(MARCADOR, "bg-hover text-fg-muted hover:bg-active hover:text-fg")}
        >
          +{resto}
        </button>
      ) : null}
    </span>
  );
}
