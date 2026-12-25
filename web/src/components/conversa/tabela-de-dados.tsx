"use client";

import { useRef } from "react";
import { BotaoIcone } from "@/components/ui/botao";
import { IconeFontes } from "@/components/ui/icones";
import type { Tabela } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import { cx } from "@/lib/cx";
import { useSobraLateral } from "@/lib/hooks/use-sobra-lateral";
import { Celula, CLASSE_DA_CELULA, TEXTO_LONGO, tipoDaColuna } from "./celula";
import { TextoComCodigos } from "./texto-com-codigos";

interface Props {
  tabela: Tabela;
  /** Abre no painel as fontes da linha (a primeira ref ganha o foco). */
  aoAbrirFontes: (refs: readonly string[]) => void;
}

/**
 * Tabela renderizada pelo código do agente. Números à direita, em mono com algarismos tabulares.
 * Em coluna estreita (celular) cada linha vira um bloco de rótulo e valor: nada fica cortado.
 * Só uma das duas formas é exibida; a outra fica em `display: none`, fora da árvore de acessibilidade.
 */
export function TabelaDeDados({ tabela, aoAbrirFontes }: Props) {
  const rolagem = useRef<HTMLDivElement>(null);
  const sobra = useSobraLateral(rolagem);
  const titulo = textoLegivel(tabela.titulo);
  const colunas = tabela.colunas.map((_, coluna) => tabela.linhas.map((linha) => linha[coluna] ?? ""));
  const tipos = colunas.map(tipoDaColuna);
  const longas = colunas.map(
    (celulas, i) => tipos[i] === "texto" && celulas.some((celula) => celula.length > TEXTO_LONGO),
  );
  const refsDaLinha = (n: number) => tabela.citacoes_por_linha[n] ?? [];
  const rotuloDasFontes = (linha: readonly string[], n: number) =>
    `Fontes de ${textoLegivel(linha[0] ?? `linha ${n + 1}`)} (${refsDaLinha(n).length})`;

  return (
    <figure className="@container flex flex-col gap-2">
      <figcaption className="text-sm font-medium text-fg">{titulo}</figcaption>

      <div className="relative hidden @tabela:block">
        <div
          ref={rolagem}
          role="region"
          aria-label={titulo}
          tabIndex={0}
          className="relative overflow-x-auto rounded-md border border-line-subtle"
        >
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="border-b border-line-subtle bg-raised text-xs text-fg-subtle">
                {tabela.colunas.map((coluna, i) => (
                  <th
                    key={coluna}
                    scope="col"
                    className={cx(
                      "h-8 px-2 font-medium whitespace-nowrap first:pl-3",
                      tipos[i] === "numero" ? "text-right" : "text-left",
                    )}
                  >
                    {textoLegivel(coluna)}
                  </th>
                ))}
                <th scope="col" className="w-9">
                  <span className="sr-only">Fontes</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {tabela.linhas.map((linha, n) => (
                <tr key={n} className="border-b border-line-subtle last:border-b-0">
                  {linha.map((celula, i) => {
                    const tipo = tipos[i] ?? "texto";
                    return (
                      <td
                        key={i}
                        className={cx(
                          "h-9 px-2 py-1.5 first:pl-3",
                          CLASSE_DA_CELULA[tipo],
                          i === 0 && "text-fg",
                          longas[i] && "min-w-36",
                        )}
                      >
                        <Celula tipo={tipo} valor={celula} />
                      </td>
                    );
                  })}
                  <td className="py-0.5 pr-1 text-right">
                    {/* Ícone, não número: nos marcadores o número é o índice da fonte, aqui seria a contagem. */}
                    <BotaoIcone
                      rotulo={rotuloDasFontes(linha, n)}
                      onClick={() => aoAbrirFontes(refsDaLinha(n))}
                      className="size-7 text-fg-subtle"
                    >
                      <IconeFontes tamanho={14} />
                    </BotaoIcone>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {/* Quando a tabela não cabe, a borda esmaece do lado em que ainda há colunas. */}
        <span
          aria-hidden
          className={cx(
            "pointer-events-none absolute inset-y-px left-px w-10 rounded-l-md bg-linear-to-r from-canvas to-canvas/0 transition-opacity duration-200",
            sobra.antes ? "opacity-100" : "opacity-0",
          )}
        />
        <span
          aria-hidden
          className={cx(
            "pointer-events-none absolute inset-y-px right-px w-10 rounded-r-md bg-linear-to-l from-canvas to-canvas/0 transition-opacity duration-200",
            sobra.depois ? "opacity-100" : "opacity-0",
          )}
        />
      </div>

      <ul
        aria-label={titulo}
        className="divide-y divide-line-subtle rounded-md border border-line-subtle @tabela:hidden"
      >
        {tabela.linhas.map((linha, n) => (
          <li key={n} className="flex items-start gap-1 py-2.5 pr-1 pl-3">
            <div className="min-w-0 flex-1">
              <p className="text-base font-medium text-fg">
                <TextoComCodigos texto={linha[0] ?? ""} />
              </p>
              <dl className="mt-1.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
                {linha.slice(1).map((celula, i) => {
                  const coluna = i + 1;
                  const tipo = tipos[coluna] ?? "texto";
                  return (
                    <div key={coluna} className="contents">
                      <dt className="text-fg-subtle">{textoLegivel(tabela.colunas[coluna] ?? "")}</dt>
                      <dd className={cx("text-fg-muted", tipo === "numero" && "font-mono text-fg")}>
                        <Celula tipo={tipo} valor={celula} />
                      </dd>
                    </div>
                  );
                })}
              </dl>
            </div>
            <BotaoIcone
              rotulo={rotuloDasFontes(linha, n)}
              onClick={() => aoAbrirFontes(refsDaLinha(n))}
              className="text-fg-subtle"
            >
              <IconeFontes />
            </BotaoIcone>
          </li>
        ))}
      </ul>
    </figure>
  );
}
