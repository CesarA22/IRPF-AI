/**
 * Os casos da máscara de números do retrato público (`retrato-publico.casos.json`) e como
 * conferir cada um. Servem ao teste de componente e ao e2e, e são os mesmos da API (#193).
 */
import dados from "./retrato-publico.casos.json" with { type: "json" };

export interface Caso {
  id: string;
  grupo:
    "cpf" | "cnpj" | "numero" | "marca" | "lista" | "pseudonimo" | "rotulo" | "atributo" | "fica" | "nome";
  /**
   * As perguntas da conversa, na ordem, antes da resposta: o nome que elas trazem é eco, e a
   * resposta não pode repeti-lo (#272). Só nos casos de nome e em alguns de "fica".
   */
  perguntas?: string[];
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

/**
 * Os grupos que a API já aplica e o web ainda não (#272, decisão do Maestro): o teste de
 * componente os marca como falha esperada ESTRITA (se um passar, o teste falha, e a marca tem de
 * sair), e o e2e e o mock do link hostil os deixam de fora. Quem aplicar a regra no web tira o
 * grupo daqui. Nada da #272 vai para staging enquanto houver grupo pendente.
 */
export const PENDENTES_NO_WEB: ReadonlySet<string> = new Set(["nome"]);

/** Os casos que o web já aplica: os do e2e e do mock do link hostil. */
export const CASOS_NO_WEB = CASOS.filter((caso) => !PENDENTES_NO_WEB.has(caso.grupo));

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

/*
 * A regra, escrita de outro jeito: a segunda opinião dos testes que comparam o que a página mostra
 * com o que a regra manda mostrar. Nada aqui usa o código da regra.
 */

/** O texto como o olho o lê: NFKC, sem o que não aparece, e cada sequência de espaços como um só. */
const aoOlho = (texto: string): string =>
  texto
    .normalize("NFKC")
    .replace(/[\p{Cf}\p{Mn}\p{Me}]|(?!\s)\p{Cc}/gu, "")
    .replace(/\s+/g, " ");

/** Sem o que a tela mostra onde não há caractere: uso privado, metade de par, código sem uso, U+FFFD. */
const semSubstituicao = (texto: string): string =>
  [...texto].filter((caractere) => !/^[\p{Cs}\p{Co}\p{Cn}\ufffd]$/u.test(caractere)).join("");

const semUrl = (texto: string): string =>
  texto.replace(/(?:%[0-9a-f]{2})+/gi, (bytes) =>
    new TextDecoder().decode(Uint8Array.from(bytes.slice(1).split("%"), (byte) => parseInt(byte, 16))),
  );

/** As entidades com nome que os testes usam. */
const NOMES: Record<string, string> = {
  amp: "&",
  colon: ":",
  comma: ",",
  middot: "\u00b7",
  not: "\u00ac",
  gt: ">",
  hyphen: "\u2010",
  lt: "<",
  nbsp: "\u00a0",
  percnt: "%",
  period: ".",
  quot: '"',
  ZeroWidthSpace: "\u200b",
};
/** Dos nomes de cima, os que o HTML aceita sem o ponto e vírgula, com mais texto logo depois. */
const SEM_PONTO_E_VIRGULA = /^&(amp|gt|lt|middot|nbsp|not|quot)/;
const semEntidade = (texto: string): string =>
  texto.replace(
    /&#([0-9]+);?|&#x([0-9a-f]+);?|&([a-z][0-9a-z]{1,31});|&(?:amp|gt|lt|middot|nbsp|not|quot)/gi,
    (tudo: string, decimal?: string, hexa?: string, nome?: string) => {
      const codigo = parseInt(decimal ?? hexa ?? "", decimal ? 10 : 16);
      if (codigo > 0x10ffff) return "\ufffd";
      if (codigo >= 0) return String.fromCodePoint(codigo);
      return (
        NOMES[nome ?? ""] ?? tudo.replace(SEM_PONTO_E_VIRGULA, (_, antigo: string) => NOMES[antigo] ?? antigo)
      );
    },
  );

/**
 * A marca escrita como texto: comentário, marca de HTML, entidade e byte em codificação de URL, com
 * a barra de escape antes.
 */
const MARCA = /\\?(?:<!--[^]*?-->|<(?!cpf:)[^\s<>][^<>]*>|&#?[0-9a-z]{1,32};|%[0-9a-f]{2})/gi;

/**
 * Toda leitura possível de um texto (ou de um HTML), já como a tela a mostra: o texto recebido, e o
 * que se vê ao normalizar, ao abrir a codificação de URL, ao abrir as entidades e ao tirar o que não
 * é caractere, em qualquer ordem e quantas vezes for, até não haver leitura nova.
 */
export function leituras(texto: string): string[] {
  const todas = new Set([texto]);
  // O conjunto cresce enquanto é percorrido: cada leitura nova também é aberta.
  for (const lida of todas) {
    for (const abrir of [aoOlho, semUrl, semEntidade, semSubstituicao]) todas.add(abrir(lida));
  }
  return [...new Set([...todas].map(aoOlho))];
}

/** A sequência: algarismos ligados por até três caracteres que não são letra, algarismo nem vírgula. */
const SEQUENCIA = /[0-9](?:(?:[^\p{L}0-9,]|\p{Lm}){0,3}[0-9])*/gu;
const ROTULO = /\[(?:CPF|CNPJ|n[uú]mero)\]/gi;

const digitosDe = (texto: string): number => texto.replace(/[^0-9]/g, "").length;

/** O texto com o rótulo no lugar de cada sequência longa. Só para texto sem marca. */
export function pelaRegra(texto: string): string {
  if (texto.search(MARCA) >= 0) throw new Error(`pelaRegra não lê marca: ${texto}`);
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
 * Serve também para o texto com marca: ela é transparente, e isso é o mesmo que tirar dela tudo o
 * que não é algarismo antes de procurar as sequências. Vale para o texto já lido (NFKC, sem
 * caractere invisível), sem rótulo nem pseudônimo, em uma passada da regra.
 */
export function algarismosQueSobram(texto: string): string {
  const semMarcas = texto.replace(/ +/g, " ").replace(MARCA, (marca) => marca.replace(/[^0-9]/g, ""));
  return semMarcas
    .replace(SEQUENCIA, (achado) => (digitosDe(achado) >= 11 ? TROCADA : achado))
    .replace(/[^0-9X]/g, "");
}

/** O que fica no lugar de cada rótulo em `revelado`: um caractere que nenhum texto usa. */
const POSTO = "\ue000";
/** A marca, como em `MARCA`, para dentro de outra expressão. O comentário vai até o primeiro fim. */
const UMA_MARCA = String.raw`\\?(?:<!--(?:(?!-->)[^])*-->|<(?!cpf:)[^\s<>][^<>]*>|&#?[0-9a-z]{1,32};|%[0-9a-f]{2})`;
/** O que pode vir entre duas partes do pseudônimo: até três sinais, e quantas marcas houver. */
const ENTRE = `(?:${UMA_MARCA})*(?:[^0-9a-z,](?:${UMA_MARCA})*){0,3}`;
const PREFIXO = ["c", "p", "f", ":"].join(ENTRE);
/**
 * O pseudônimo de CPF: o que vier entre `<cpf:` e `>`, ou só `cpf:` e quatro hexadecimais ou mais,
 * sem letra nem algarismo colado no fim (com oito seguidos, com qualquer coisa colada). A página o
 * procura por caminhos, e não por expressão regular: esta, com a marca opcional em cada ponto, pode
 * demorar demais em um texto hostil, e só serve para os textos curtos dos testes. Com `u`, o limite
 * conta caracteres, e não as duas metades de um emoji.
 */
const PSEUDONIMO = new RegExp(
  `<${ENTRE}${PREFIXO}(?:${UMA_MARCA}|[^<>])*>|` +
    `${PREFIXO}(?:${ENTRE}[0-9a-f]){4,}(?:(?<=[0-9a-f]{8})|(?![0-9a-z]))`,
  "iu",
);
/** Algarismos e rótulos ligados: o que a regra não deixa na tela quando há dos dois. */
const COM_ROTULO = /[0-9\ue000](?:(?:[^\p{L}0-9,\ue000]|\p{Lm}){0,3}[0-9\ue000])*/gu;

/**
 * O que alguma leitura de um bloco de texto ainda mostra e a regra proíbe: número longo, algarismo
 * ligado a um rótulo ou pseudônimo de CPF. Null quando nenhuma mostra nada.
 */
export function revelado(bloco: string): string | null {
  for (const lida of leituras(bloco)) {
    if (PSEUDONIMO.test(lida)) return `pseudônimo em ${JSON.stringify(lida)}`;
    const semMarcas = lida
      .replace(ROTULO, POSTO)
      .replace(MARCA, (marca) => marca.replace(/[^0-9\ue000]/g, ""));
    for (const [achado] of semMarcas.matchAll(COM_ROTULO)) {
      const digitos = digitosDe(achado);
      if (digitos >= 11) return `número longo em ${JSON.stringify(lida)}`;
      if (digitos > 0 && achado.includes(POSTO)) return `resto de número em ${JSON.stringify(lida)}`;
    }
  }
  return null;
}
