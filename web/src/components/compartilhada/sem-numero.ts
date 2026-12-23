import {
  CNPJ_PUBLICO,
  comRotulos,
  CPF_PUBLICO,
  emBranco,
  faixasDeNumero,
  NUMERO_PUBLICO,
  temNumero,
} from "@/lib/publico/numeros";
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

/** Quantas vezes, no máximo, a codificação de URL é desfeita: um endereço pode vir codificado mais de uma vez. */
const VOLTAS = 5;

/**
 * O endereço como quem o abre vai ler: sem a codificação de URL (`%2E` é ponto), por mais de uma
 * vez que ela tenha sido aplicada. Cada trecho codificado é aberto sozinho, para um `%` solto em
 * outro ponto do endereço não impedir a leitura do resto.
 */
function decodificado(valor: string): string {
  let lido = valor;
  for (let volta = 0; volta < VOLTAS; volta += 1) {
    const aberto = lido.replace(/(?:%[0-9a-f]{2})+/gi, (trecho) => {
      try {
        return decodeURIComponent(trecho);
      } catch {
        return trecho;
      }
    });
    if (aberto === lido) break;
    lido = aberto;
  }
  return lido;
}

/** O valor de atributo que tem CPF, CNPJ ou número longo, lido sem a codificação de URL e com `+` como espaço. */
function sensivel(valor: unknown): boolean {
  if (typeof valor !== "string" && typeof valor !== "number") return false;
  const lido = decodificado(String(valor));
  return [lido, lido.replaceAll("+", " ")].some(temNumero);
}

/** O texto que a pessoa lê em um nó, na ordem. O HTML escrito no markdown aparece como texto. */
const textoLido = (no: No): string =>
  no.type === "text" || no.type === "raw" ? (no.value ?? "") : (no.children ?? []).map(textoLido).join("");

/**
 * O endereço que já chegou com um rótulo no lugar de um número, trocado antes de vir para cá: ele
 * não leva mais a lugar nenhum.
 */
const cortado = (valor: unknown): boolean =>
  typeof valor === "string" &&
  [CPF_PUBLICO, CNPJ_PUBLICO, NUMERO_PUBLICO].some((rotulo) => decodificado(valor).includes(rotulo));

/**
 * Antes de olhar o texto: a imagem vira o texto alternativo dela (a página não carrega imagem), e
 * o atributo com CPF, CNPJ ou número longo sai inteiro, seja endereço de link, dica, id de nota
 * ou classe. O link que perde o endereço continua na página, como texto.
 *
 * O pseudônimo escrito sem escape (`<cpf:…>`) é lido pelo markdown como link automático, de
 * endereço `cpf:…`: volta a ser o texto que era, com os delimitadores, e sai como pseudônimo.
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
    if (filho.tagName === "a" && /^cpf:/i.test(String(filho.properties?.href ?? ""))) {
      filhos[i] = { type: "text", value: `<${textoLido(filho)}>` };
      return;
    }
    for (const [nome, valor] of Object.entries(filho.properties ?? {})) {
      const sai =
        (Array.isArray(valor) ? valor : [valor]).some(sensivel) || (nome === "href" && cortado(valor));
      if (sai) delete filho.properties?.[nome];
    }
    preparar(filho);
  });
}

const emLinha = (no: No): boolean =>
  no.type === "text" ||
  no.type === "raw" ||
  (no.type === "element" && EM_LINHA.has(no.tagName ?? "") && (no.children ?? []).every(emLinha));

/**
 * O que o navegador escreve na linha antes do primeiro texto de um bloco, e que não está na
 * árvore: os números das listas numeradas ("529. " antes do item, "1. 2. " em lista dentro de
 * lista). Quem lê vê esse número colado ao texto do item.
 */
interface Antes {
  texto: string;
  /** As listas que escrevem esses números. */
  listas: No[];
}
const NADA: Antes = { texto: "", listas: [] };

const numerada = (no: No): boolean => no.type === "element" && no.tagName === "ol";

/** O número com que a lista começa. Sem o atributo, 1. */
function primeiroNumero(lista: No): number {
  const inicio = Number(lista.properties?.start ?? 1);
  return Number.isFinite(inicio) ? inicio : 1;
}

/** A lista deixa de mostrar número: vira lista de marcadores, com os mesmos itens. */
function semNumeracao(listas: No[]): void {
  for (const lista of listas) {
    lista.tagName = "ul";
    delete lista.properties?.start;
  }
}

/**
 * A unidade é o bloco (parágrafo, item, célula, título). O texto visível dele é montado
 * atravessando todos os nós da mesma linha (negrito, itálico, código, link, texto alternativo), e
 * a regra é aplicada uma vez a esse texto inteiro. Se ele tem CPF, CNPJ ou número longo, o
 * conteúdo do bloco INTEIRO vira texto simples, já com `[CPF]`, `[CNPJ]` ou `[número]`: perde a
 * formatação, e não sobra pedaço do número. Blocos diferentes não são juntados: o número de uma
 * célula não se liga ao da célula ao lado.
 *
 * O número do item de lista numerada conta como começo do texto do item. Se ele completa um
 * número longo ("529. " e "982.247-25"), o texto do item sai e a lista perde a numeração.
 */
function limpar(pai: No, antes: Antes = NADA): void {
  const limpos: No[] = [];
  let trecho: No[] = [];
  // Só o primeiro conteúdo do bloco fica na linha dos números de lista.
  let naLinha = antes;
  let itens = 0;
  const fechar = () => {
    const texto = trecho.map(textoLido).join("");
    if (emBranco(texto)) {
      limpos.push(...trecho);
      trecho = [];
      return;
    }
    const { texto: numeros, listas } = naLinha;
    naLinha = NADA;
    const faixas = faixasDeNumero(numeros + texto);
    const noNumeroDaLista = faixas.some((faixa) => faixa.de < numeros.length);
    if (noNumeroDaLista) semNumeracao(listas);
    // O que há para trocar no texto do trecho, já sem contar o número da lista.
    const noTexto = faixas
      .filter((faixa) => faixa.ate > numeros.length)
      .map((faixa) => ({
        ...faixa,
        de: Math.max(0, faixa.de - numeros.length),
        ate: faixa.ate - numeros.length,
      }));
    if (noTexto.length === 0) limpos.push(...trecho);
    else limpos.push({ type: "text", value: comRotulos(texto, noTexto) });
    trecho = [];
  };
  for (const filho of pai.children ?? []) {
    if (emLinha(filho)) {
      trecho.push(filho);
      continue;
    }
    fechar();
    if (filho.type === "element") {
      let dele = NADA;
      if (!emBranco(textoLido(filho))) {
        dele = naLinha;
        naLinha = NADA;
      }
      if (numerada(pai) && filho.tagName === "li") {
        dele = { texto: `${dele.texto}${primeiroNumero(pai) + itens}. `, listas: [...dele.listas, pai] };
        itens += 1;
      }
      limpar(filho, dele);
    }
    limpos.push(filho);
  }
  fechar();
  pai.children = limpos;
}

/**
 * A barreira de CPF, CNPJ e número longo do link público sobre o texto que a pessoa LÊ, e não
 * sobre o markdown: roda na árvore de HTML, no servidor, depois de o markdown ser interpretado e
 * antes de existir HTML. É ali que `529\.982…`, `&period;`, `&#53;` e `**529**.982…` já viraram
 * o texto da tela, e que um número partido entre negrito, código e link volta a ser um texto só.
 * É a ÚNICA passada sobre a resposta: nada é trocado no markdown antes dela. A regra do que sai
 * está em `lib/publico/numeros.ts`. Roda antes de qualquer outro passo que leia a árvore.
 */
export function rehypeSemNumero() {
  return (arvore: No): void => {
    preparar(arvore);
    limpar(arvore);
  };
}
