/**
 * Os casos da máscara de números do retrato público (`retrato-publico.casos.json`) e como
 * conferir cada um. Servem ao teste de componente e ao e2e, e são os mesmos da API (#193).
 */
import dados from "./retrato-publico.casos.json" with { type: "json" };

export interface Caso {
  id: string;
  grupo: "cpf" | "cnpj" | "numero" | "lista" | "pseudonimo" | "atributo" | "fica";
  /** O conteúdo de uma resposta do assistente, como chega no retrato. */
  markdown: string;
  /** Não pode aparecer no que se lê nem em atributo, comparado depois de `junto`. */
  esconde: string[];
  /** Trechos que têm de estar no que se lê. */
  mostra: string[];
}

export const CASOS = dados.casos as Caso[];

/** O que a página pública escreve no lugar de um número. */
export const ROTULOS = ["[CPF]", "[CNPJ]", "[número]"];

/** Só letras, algarismos e dois-pontos: é como o olho junta o que o HTML separa. */
export const junto = (texto: string): string => texto.normalize("NFKC").replace(/[^0-9a-z:]/gi, "");

/**
 * O texto de um elemento com o número que o navegador escreve antes de cada item de lista
 * numerada. Esse número aparece na tela e não está em `textContent` nem em `innerText`.
 * Sem dependência de fora: no e2e, a função é enviada inteira ao navegador.
 */
export function lidoComNumeros(no: Node): string {
  if (no.nodeType === 3) return no.nodeValue ?? "";
  if (no.nodeType !== 1) return "";
  const elemento = no as Element;
  let numero = elemento.tagName === "OL" ? Number(elemento.getAttribute("start") ?? 1) : null;
  let texto = "";
  for (const filho of Array.from(elemento.childNodes)) {
    if (numero !== null && filho.nodeType === 1 && (filho as Element).tagName === "LI") {
      texto += `${numero}. `;
      numero += 1;
    }
    texto += lidoComNumeros(filho);
  }
  return texto;
}
