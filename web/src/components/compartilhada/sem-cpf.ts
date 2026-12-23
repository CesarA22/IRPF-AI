import { semCpf, temCpf } from "@/lib/publico/cpf";
import type { No } from "./tabelas";

/** O que fica na mesma linha de leitura: o texto de dentro continua o texto de fora. */
const EM_LINHA = new Set([
  "a",
  "abbr",
  "b",
  "br",
  "cite",
  "code",
  "del",
  "em",
  "i",
  "ins",
  "kbd",
  "mark",
  "q",
  "s",
  "samp",
  "small",
  "span",
  "strong",
  "sub",
  "sup",
  "u",
  "var",
]);

function decodificado(valor: string): string {
  try {
    return decodeURIComponent(valor);
  } catch {
    return valor;
  }
}

const sensivel = (valor: unknown): boolean =>
  (typeof valor === "string" || typeof valor === "number") &&
  (temCpf(String(valor)) || temCpf(decodificado(String(valor))));

/**
 * Antes de olhar o texto: a imagem vira o texto alternativo dela (a página não carrega imagem), e
 * o atributo com CPF sai inteiro, seja endereço de link, dica, id de nota ou classe.
 */
function preparar(no: No): void {
  const filhos = no.children ?? [];
  filhos.forEach((filho, i) => {
    if (filho.type !== "element") return;
    if (filho.tagName === "img") {
      const alternativo = filho.properties?.alt;
      filhos[i] = { type: "text", value: typeof alternativo === "string" ? alternativo : "" };
      return;
    }
    for (const [nome, valor] of Object.entries(filho.properties ?? {})) {
      if ((Array.isArray(valor) ? valor : [valor]).some(sensivel)) delete filho.properties?.[nome];
    }
    preparar(filho);
  });
}

const emLinha = (no: No): boolean =>
  no.type === "text" ||
  no.type === "raw" ||
  (no.type === "element" && EM_LINHA.has(no.tagName ?? "") && (no.children ?? []).every(emLinha));

/** O texto que a pessoa lê em um nó, na ordem. O HTML escrito no markdown aparece como texto. */
const textoLido = (no: No): string =>
  no.type === "text" || no.type === "raw" ? (no.value ?? "") : (no.children ?? []).map(textoLido).join("");

/**
 * Em cada bloco (parágrafo, item, célula, título), junta o texto dos nós seguidos que ficam na
 * mesma linha, atravessando negrito, itálico, código e link. Se o texto juntado tem CPF, o trecho
 * inteiro vira texto simples, já com `[CPF]`: perde a formatação, e não mostra o dado.
 */
function limpar(pai: No): void {
  const limpos: No[] = [];
  let trecho: No[] = [];
  const fechar = () => {
    const texto = trecho.map(textoLido).join("");
    const [unico] = trecho;
    if (!temCpf(texto)) limpos.push(...trecho);
    else if (trecho.length === 1 && unico?.type === "element") {
      // O trecho inteiro dentro de um só negrito, ou de um só link: ele fica, e a limpeza é dentro.
      limpar(unico);
      limpos.push(unico);
    } else limpos.push({ type: "text", value: semCpf(texto) });
    trecho = [];
  };
  for (const filho of pai.children ?? []) {
    if (emLinha(filho)) {
      trecho.push(filho);
      continue;
    }
    fechar();
    if (filho.type === "element") limpar(filho);
    limpos.push(filho);
  }
  fechar();
  pai.children = limpos;
}

/**
 * A barreira de CPF do link público sobre o texto que a pessoa LÊ, e não sobre o markdown: roda
 * na árvore de HTML, depois de o markdown ser interpretado. É ali que `529\.982…`, `&period;`,
 * `&#53;` e `**529**.982…` já viraram o texto da tela, e que um CPF partido entre negrito, código
 * e link volta a ser um texto só. Roda antes de qualquer outro passo que leia a árvore.
 */
export function rehypeSemCpf() {
  return (arvore: No): void => {
    preparar(arvore);
    limpar(arvore);
  };
}
