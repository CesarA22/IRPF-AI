import { Selo } from "@/components/ui/selo";
import { TextoComCodigos } from "./texto-com-codigos";

/*
 * O tipo e a aparência das células de tabela. Sem estado e sem evento: serve à tabela da conversa
 * (no navegador) e à tabela do link público (renderizada no servidor).
 */

export type TipoDeColuna = "numero" | "codigo" | "status" | "texto";

const NUMERO = /^(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?\s?%?$/;
const CODIGO = /^(?:[A-Z]{1,4}(?:-[A-Z0-9]+)+|V\d{2})$/;
const STATUS = new Set(["aprovado", "proposto"]);
const VAZIO = "—";

/** O tipo vale para a coluna inteira: decide alinhamento e fonte. Célula vazia (—) não conta. */
export function tipoDaColuna(celulas: readonly string[]): TipoDeColuna {
  const preenchidas = celulas.filter((celula) => celula !== VAZIO && celula !== "");
  if (preenchidas.length === 0) return "texto";
  if (preenchidas.every((celula) => NUMERO.test(celula))) return "numero";
  if (preenchidas.every((celula) => CODIGO.test(celula))) return "codigo";
  if (preenchidas.every((celula) => STATUS.has(celula))) return "status";
  return "texto";
}

/** A partir daqui a coluna de texto ganha largura mínima, e a tabela rola de lado se faltar espaço. */
export const TEXTO_LONGO = 24;

export const CLASSE_DA_CELULA: Record<TipoDeColuna, string> = {
  numero: "text-right font-mono text-fg whitespace-nowrap",
  codigo: "text-fg-muted whitespace-nowrap",
  status: "whitespace-nowrap",
  texto: "text-fg-muted",
};

export function Celula({ tipo, valor }: { tipo: TipoDeColuna; valor: string }) {
  if (tipo === "status" && STATUS.has(valor)) {
    return <Selo tom={valor === "proposto" ? "aviso" : "neutro"}>{valor}</Selo>;
  }
  return <TextoComCodigos texto={valor} />;
}
