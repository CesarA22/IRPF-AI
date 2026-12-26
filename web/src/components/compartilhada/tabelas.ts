import { TEXTO_LONGO, tipoDaColuna, type TipoDeColuna } from "@/components/conversa/celula";

/** O pedaço da árvore de HTML (hast) que este passo lê e anota. */
export interface No {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: No[];
}

/** Como a célula sai na tela: o tipo da coluna dela, ou texto longo (ganha largura mínima). */
export type TipoDeCelula = TipoDeColuna | "texto-longo";

const ehElemento = (no: No | undefined, tag: string): no is No =>
  no?.type === "element" && no.tagName === tag;
const filhos = (no: No, tag: string): No[] => (no.children ?? []).filter((filho) => ehElemento(filho, tag));
const textoDe = (no: No): string =>
  no.type === "text" ? (no.value ?? "") : (no.children ?? []).map(textoDe).join("");
const filhosDe = (no: No): No[] => no.children ?? [];
const celulasDe = (linha: No): No[] =>
  filhosDe(linha).filter((celula) => ehElemento(celula, "td") || ehElemento(celula, "th"));

/** O parágrafo só em negrito logo antes da tabela é o título dela: é assim que a resposta é escrita. */
function tituloEm(no: No | undefined): string | null {
  if (!ehElemento(no, "p")) return null;
  const partes = filhosDe(no).filter((parte) => parte.type !== "text" || (parte.value ?? "").trim() !== "");
  const unica = partes.length === 1 ? partes[0] : undefined;
  return ehElemento(unica, "strong") ? textoDe(unica).trim() || null : null;
}

function anotar(tabela: No, titulo: string | null): void {
  const cabecalho = filhos(tabela, "thead").flatMap((grupo) => filhos(grupo, "tr"));
  const corpo = filhos(tabela, "tbody").flatMap((grupo) => filhos(grupo, "tr"));
  const colunas = Math.max(0, ...[...cabecalho, ...corpo].map((linha) => celulasDe(linha).length));
  const tipos = Array.from({ length: colunas }, (_, i): TipoDeCelula => {
    const celulas = corpo.map((linha) => {
      const celula = celulasDe(linha)[i];
      return celula ? textoDe(celula).trim() : "";
    });
    const tipo = tipoDaColuna(celulas);
    return tipo === "texto" && celulas.some((celula) => celula.length > TEXTO_LONGO) ? "texto-longo" : tipo;
  });
  for (const linha of [...cabecalho, ...corpo]) {
    celulasDe(linha).forEach((celula, i) => {
      celula.properties = { ...celula.properties, "data-tipo": tipos[i] ?? "texto" };
    });
  }
  if (titulo) tabela.properties = { ...tabela.properties, "data-titulo": titulo };
}

function percorrer(no: No): void {
  let anterior: No | undefined;
  for (const filho of filhosDe(no)) {
    if (filho.type !== "element") continue;
    if (filho.tagName === "table") anotar(filho, tituloEm(anterior));
    else percorrer(filho);
    anterior = filho;
  }
}

/**
 * Prepara as tabelas do markdown para a tela, ainda na árvore: cada célula ganha o tipo da coluna
 * (`data-tipo`: número à direita e em mono, código, status, texto) e a tabela ganha o título
 * (`data-titulo`) quando há um logo antes dela. A árvore é do servidor: nada disto roda no
 * navegador.
 */
export function rehypeTabelas() {
  return (arvore: No): void => percorrer(arvore);
}
