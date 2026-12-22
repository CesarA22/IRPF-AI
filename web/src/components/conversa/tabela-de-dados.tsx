"use client";

import { useRef } from "react";
import { BotaoIcone } from "@/components/ui/botao";
import { IconeFontes } from "@/components/ui/icones";
import { Selo } from "@/components/ui/selo";
import type { Tabela } from "@/lib/api/tipos";
import { cx } from "@/lib/cx";
import { useSobraLateral } from "@/lib/hooks/use-sobra-lateral";
import { TextoComCodigos } from "./texto-com-codigos";

type Tipo = "numero" | "codigo" | "status" | "texto";

const NUMERO = /^(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?\s?%?$/;
const CODIGO = /^[A-Z]{1,4}(?:-[A-Z0-9]+)+$/;
const STATUS = new Set(["aprovado", "proposto"]);
const VAZIO = "—";

/** O tipo vale para a coluna inteira: decide alinhamento e fonte. Célula vazia (—) não conta. */
export function tipoDaColuna(celulas: readonly string[]): Tipo {
  const preenchidas = celulas.filter((celula) => celula !== VAZIO && celula !== "");
  if (preenchidas.length === 0) return "texto";
  if (preenchidas.every((celula) => NUMERO.test(celula))) return "numero";
  if (preenchidas.every((celula) => CODIGO.test(celula))) return "codigo";
  if (preenchidas.every((celula) => STATUS.has(celula))) return "status";
  return "texto";
}

/** A partir daqui a coluna de texto ganha largura mínima, e a tabela rola de lado se faltar espaço. */
const TEXTO_LONGO = 24;

const CELULA: Record<Tipo, string> = {
  numero: "text-right font-mono text-fg whitespace-nowrap",
  codigo: "text-fg-muted whitespace-nowrap",
  status: "whitespace-nowrap",
  texto: "text-fg-muted",
};

function Celula({ tipo, valor }: { tipo: Tipo; valor: string }) {
  if (tipo === "status" && STATUS.has(valor)) {
    return <Selo tom={valor === "proposto" ? "aviso" : "neutro"}>{valor}</Selo>;
  }
  return <TextoComCodigos texto={valor} />;
}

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
  const colunas = tabela.colunas.map((_, coluna) => tabela.linhas.map((linha) => linha[coluna] ?? ""));
  const tipos = colunas.map(tipoDaColuna);
  const longas = colunas.map(
    (celulas, i) => tipos[i] === "texto" && celulas.some((celula) => celula.length > TEXTO_LONGO),
  );
  const refsDaLinha = (n: number) => tabela.citacoes_por_linha[n] ?? [];
  const rotuloDasFontes = (linha: readonly string[], n: number) =>
    `Fontes de ${linha[0] ?? `linha ${n + 1}`} (${refsDaLinha(n).length})`;

  return (
    <figure className="@container flex flex-col gap-2">
      <figcaption className="text-sm font-medium text-fg">{tabela.titulo}</figcaption>

      <div className="relative hidden @tabela:block">
        <div
          ref={rolagem}
          role="region"
          aria-label={tabela.titulo}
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
                    {coluna}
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
                          CELULA[tipo],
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
        aria-label={tabela.titulo}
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
                      <dt className="text-fg-subtle">{tabela.colunas[coluna]}</dt>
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
