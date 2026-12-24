/**
 * Os casos da máscara de números do retrato público (`retrato-publico.casos.json`) e como
 * conferir cada um. Servem ao teste de componente e ao e2e, e são os mesmos da API (#193).
 */
import dados from "./retrato-publico.casos.json" with { type: "json" };

export interface Caso {
  id: string;
  grupo: "cpf" | "cnpj" | "numero" | "marca" | "lista" | "pseudonimo" | "rotulo" | "atributo" | "fica";
  /** O conteúdo de uma resposta do assistente, como chega no retrato. */
  markdown: string;
  /** Não pode aparecer no que se lê nem em atributo, comparado depois de `junto`. */
  esconde: string[];
  /** Trechos que têm de estar no que se lê. */
  mostra: string[];
  /**
   * O texto EXATO de cada bloco visível da resposta, na ordem (parágrafo, título, item de lista,
   * célula, bloco de código), como `blocosLidos` o devolve. É o que pega a sobra: um pedaço do
   * número que fica na tela ao lado do rótulo.
   */
  blocos: string[];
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

/** Um bloco da resposta, como o navegador o mostra. */
export interface BlocoLido {
  /** O texto do bloco pelo `textContent` dos nós dele. */
  texto: string;
  /**
   * O mesmo bloco pelo `innerText` (o que está na tela), quando o bloco é um elemento inteiro
   * (parágrafo, célula, título) e o ambiente tem `innerText`. Senão, `null`.
   */
  naTela: string | null;
}

/**
 * Os blocos de texto de cada elemento, na ordem: cada trecho seguido de texto e de elementos em
 * linha (negrito, itálico, código, link), até o próximo elemento de bloco. Toda sequência de
 * espaços vira um espaço, e o item de lista numerada começa pelo número que o navegador escreve
 * ("7. texto"). É a mesma unidade em que a regra é aplicada, lida do HTML pronto.
 * Sem dependência de fora: no e2e, a função é enviada inteira ao navegador, e lê todas as
 * respostas da página de uma vez.
 */
export function blocosDeCada(raizes: Node[]): BlocoLido[][] {
  const EM_LINHA = new Set(
    "A ABBR B BR CITE CODE DEL EM I INS KBD MARK Q S SAMP SMALL SPAN STRONG SUB SUP U VAR".split(" "),
  );
  // O comentário entra na linha sem escrever nada: o servidor põe um entre dois textos vizinhos.
  const emLinha = (no: Node): boolean =>
    no.nodeType === 3 ||
    no.nodeType === 8 ||
    (no.nodeType === 1 && EM_LINHA.has((no as Element).tagName) && Array.from(no.childNodes).every(emLinha));
  const junta = (texto: string): string => texto.replace(/\s+/g, " ").trim();
  return raizes.map((raiz) => {
    const blocos: BlocoLido[] = [];
    /** Devolve o número de lista que ninguém usou: o item sem texto mostra só o número. */
    const andar = (pai: Node, antes: string): string => {
      const filhos = Array.from(pai.childNodes);
      const inteiro = pai.nodeType === 1 && filhos.every(emLinha);
      let pendente = antes;
      let trecho = "";
      let item =
        pai.nodeType === 1 && (pai as Element).tagName === "OL"
          ? Number((pai as Element).getAttribute("start") ?? 1)
          : null;
      const fechar = () => {
        const texto = junta(trecho);
        trecho = "";
        if (texto === "") return;
        const naTela = inteiro ? (pai as HTMLElement).innerText : undefined;
        blocos.push({
          texto: pendente + texto,
          naTela: typeof naTela === "string" ? pendente + junta(naTela) : null,
        });
        pendente = "";
      };
      for (const filho of filhos) {
        if (emLinha(filho)) {
          if (filho.nodeType !== 8) trecho += filho.textContent ?? "";
          continue;
        }
        fechar();
        if (filho.nodeType !== 1) continue;
        let dele = "";
        if (junta(filho.textContent ?? "") !== "") {
          dele = pendente;
          pendente = "";
        }
        if (item !== null && (filho as Element).tagName === "LI") {
          dele += `${item}. `;
          item += 1;
        }
        const sobra = junta(andar(filho, dele));
        if (sobra !== "") blocos.push({ texto: sobra, naTela: null });
      }
      fechar();
      return pendente;
    };
    andar(raiz, "");
    return blocos;
  });
}

/** Os blocos de texto de um elemento só. */
export const blocosLidos = (raiz: Node): BlocoLido[] => blocosDeCada([raiz])[0] ?? [];

/**
 * O HTML com a codificação de URL desfeita (`%2E` é ponto), por mais de uma vez que ela tenha
 * sido aplicada: é como quem abre o endereço o lê.
 */
export function semCodificacao(html: string): string {
  let lido = html;
  for (let volta = 0; volta < 5; volta += 1) {
    const aberto = lido.replace(/%[0-9a-f]{2}/gi, (par) => {
      try {
        return decodeURIComponent(par);
      } catch {
        return par;
      }
    });
    if (aberto === lido) break;
    lido = aberto;
  }
  return lido;
}

/*
 * A regra, escrita de outro jeito: a segunda opinião dos testes que comparam o que a página mostra
 * com o que a regra manda mostrar. Vale para o texto já lido (NFKC, sem caractere invisível), sem
 * rótulo nem pseudônimo.
 */

/** A sequência: algarismos ligados por até três caracteres que não são letra, algarismo nem vírgula. */
const SEQUENCIA = /[0-9](?:(?:[^\p{L}0-9,]|\p{Lm}){0,3}[0-9])*/gu;
/** A marca de HTML escrita como texto: comentário, marca e entidade, com a barra de escape antes. */
const MARCA = /\\?(?:<!--[^]*?-->|<(?!cpf:)[^\s<>][^<>]*>|&(?!lt;cpf:)#?[0-9a-z]{1,32};)/gi;

const digitosDe = (texto: string): number => texto.replace(/[^0-9]/g, "").length;

/** O texto com o rótulo no lugar de cada sequência longa. Só para texto sem marca de HTML. */
export function pelaRegra(texto: string): string {
  if (texto.search(MARCA) >= 0) throw new Error(`pelaRegra não lê marca de HTML: ${texto}`);
  return texto.replace(SEQUENCIA, (achado) => {
    const digitos = digitosDe(achado);
    if (digitos < 11) return achado;
    return digitos === 11 ? "[CPF]" : digitos === 14 ? "[CNPJ]" : "[número]";
  });
}

/** O que fica no lugar de cada sequência trocada em `algarismosQueSobram`. */
export const TROCADA = "X";

/**
 * Os algarismos que a regra deixa na tela, em ordem, com `X` no lugar de cada sequência trocada.
 * Serve também para o texto com marca de HTML: a marca é transparente, e isso é o mesmo que tirar
 * dela tudo o que não é algarismo antes de procurar as sequências.
 */
export function algarismosQueSobram(texto: string): string {
  const semMarcas = texto.replace(/ +/g, " ").replace(MARCA, (marca) => marca.replace(/[^0-9]/g, ""));
  return semMarcas
    .replace(SEQUENCIA, (achado) => (digitosDe(achado) >= 11 ? TROCADA : achado))
    .replace(/[^0-9X]/g, "");
}
