/**
 * A barreira de dado pessoal em número das páginas públicas: CPF, CNPJ e qualquer número longo.
 * A API já entrega o link público sem eles; isto é o que o web faz por conta própria antes de
 * mostrar qualquer texto a quem não tem sessão. A regra é a mesma da API (#193), e os casos de
 * teste são os mesmos nos dois lados: `data/seed/privacidade/retrato_publico.json`.
 *
 * A busca é feita no texto VISÍVEL normalizado, e não nas variações de formato:
 *
 * 1. Leitura, com o mapa de volta para o texto recebido. Cada caractere passa pela compatibilidade
 *    Unicode (NFKC), com os algarismos de qualquer escrita em ASCII. Sai o que não ocupa lugar na
 *    tela (largura zero, hífen invisível, marca combinante, caractere de controle). Traço, barra e
 *    ponto de outras formas viram os do teclado. Toda sequência de espaços (espaço, tabulação,
 *    espaço que não quebra, espaço fino, preenchimento em branco, quebra de linha) vira um espaço
 *    só, que é como o navegador a mostra.
 * 2. Sequência de dígitos: algarismos ligados por nada ou por até três separadores seguidos
 *    (espaço, ponto, hífen, barra, barra invertida, sublinhado). A pontuação não importa, nem os
 *    dígitos verificadores: um CPF digitado errado continua sendo dado pessoal.
 * 3. Toda sequência com 11 dígitos ou mais sai inteira: 11 vira `[CPF]`, 14 vira `[CNPJ]`, e
 *    qualquer outro tamanho vira `[número]`. Um CPF seguido de um ano forma 15 dígitos e sai
 *    também. Com menos de 11 (data, ano, valor em reais, que a vírgula separa), fica como veio.
 *
 * Sai também o pseudônimo que a API põe no lugar do CPF (`<cpf:…>`). O resto do texto não muda.
 * Vale só para o retrato público: na conversa, CNPJ e números aparecem como sempre.
 */
import { emAscii } from "@/lib/chat/cpf";

/** O que a página pública mostra no lugar de cada número. São os mesmos textos da API. */
export const CPF_PUBLICO = "[CPF]";
export const CNPJ_PUBLICO = "[CNPJ]";
export const NUMERO_PUBLICO = "[número]";

/** A partir de quantos dígitos uma sequência sai. */
const MINIMO_DE_DIGITOS = 11;

/**
 * Não ocupam lugar na tela: formatação invisível, marcas que se combinam com a letra anterior e
 * caracteres de controle. Tabulação e quebra de linha são controle e ficam: valem como espaço.
 */
const INVISIVEL = /(?![\t\n\v\f\r])[\p{Cf}\p{Mn}\p{Me}\p{Cc}]/u;
const QUEBRA = /[\n\v\f\r\u2028\u2029]/;
/** Espaço de qualquer largura, e o que ocupa lugar sem mostrar nada (preenchimento, braille vazio). */
const ESPACO = /[\s\p{Zs}\u115f\u1160\u2800\u3164\uffa0]/u;
/** Formas de traço, barra, barra invertida e ponto que se leem como as do teclado. */
const TRACO = /[\p{Pd}\u02d7\u2043\u2212]/u;
const BARRA = /[\u2044\u2215\u29f8]/;
const BARRA_INVERTIDA = /[\u2216\u29f5\u29f9]/;
const PONTO = /[\u00b7\u2022\u2027\u2219\u22c5\u30fb\u3002]/;

/** Algarismos ligados por nada ou por até três separadores seguidos. */
const SEQUENCIA = /[0-9](?:[ ./\\_-]{0,3}[0-9])*/g;
/**
 * O pseudônimo do CPF (`<cpf:…>`), inteiro ou só com o miolo. No markdown os delimitadores podem
 * vir como entidade (`&lt;` e `&gt;`): saem junto.
 */
const PSEUDONIMO = /(?:<|&lt;)cpf:[^<>\s&]*(?:>|&gt;)|cpf:[0-9a-f]{8,}/gi;
/** Sem algarismo, sem "cpf:" e sem caractere fora do ASCII, não há o que procurar. */
const podeTer = (texto: string): boolean => /[0-9]|cpf:/i.test(texto) || /\P{ASCII}/u.test(texto);

export interface Leitura {
  /**
   * `false` para o markdown ainda não interpretado: ali a quebra de linha pode separar blocos
   * (itens de lista, linhas de tabela), e por isso corta a sequência. No texto que o navegador
   * mostra corrido, que é o padrão, a quebra de linha é lida como um espaço.
   */
  corrido?: boolean;
}

/** Um caractere já normalizado, como é lido. Vazio quando não aparece na tela. */
function simples(caractere: string, corrido: boolean): string {
  if (INVISIVEL.test(caractere)) return "";
  if (!corrido && QUEBRA.test(caractere)) return "\n";
  if (ESPACO.test(caractere)) return " ";
  if (caractere.charCodeAt(0) < 128) return caractere;
  if (TRACO.test(caractere)) return "-";
  if (BARRA.test(caractere)) return "/";
  if (BARRA_INVERTIDA.test(caractere)) return "\\";
  if (PONTO.test(caractere)) return ".";
  return caractere;
}

/**
 * O caractere como é lido. A compatibilidade Unicode vem primeiro, e pode abrir um caractere em
 * vários (as reticências viram três pontos, a fração vira algarismo, barra e algarismo).
 */
function lidoDe(caractere: string, corrido: boolean): string {
  if (caractere.charCodeAt(0) < 128) return simples(caractere, corrido);
  let lido = "";
  for (const parte of emAscii(caractere)) lido += simples(parte, corrido);
  return lido;
}

/** O texto não mostra nada: é vazio, ou só tem espaço e caractere que não aparece. */
export function emBranco(texto: string): boolean {
  for (const caractere of texto) if (lidoDe(caractere, true).trim() !== "") return false;
  return true;
}

/** O que entra no lugar de uma sequência, pelo número de dígitos dela. */
function rotuloDe(digitos: number): string {
  if (digitos === 11) return CPF_PUBLICO;
  if (digitos === 14) return CNPJ_PUBLICO;
  return NUMERO_PUBLICO;
}

/** Um trecho a esconder: onde começa e termina no texto recebido, e o que entra no lugar. */
export interface Faixa {
  de: number;
  ate: number;
  rotulo: string;
}

/**
 * Os trechos do texto que não podem aparecer em uma página pública: sequências de 11 dígitos ou
 * mais e pseudônimos de CPF. Em ordem, sem sobreposição, com as posições do texto recebido (e não
 * do texto normalizado).
 */
export function faixasDeNumero(texto: string, { corrido = true }: Leitura = {}): Faixa[] {
  if (!podeTer(texto)) return [];
  // O texto como é lido, e de onde veio cada caractere dele.
  let lido = "";
  const inicio: number[] = [];
  const fim: number[] = [];
  let posicao = 0;
  for (const caractere of texto) {
    const depois = posicao + caractere.length;
    for (const visto of lidoDe(caractere, corrido)) {
      // Uma sequência de espaços é lida como um espaço só.
      if (visto === " " && lido.endsWith(" ")) continue;
      for (let i = 0; i < visto.length; i += 1) {
        inicio.push(posicao);
        fim.push(depois);
      }
      lido += visto;
    }
    posicao = depois;
  }

  const achadas: Faixa[] = [];
  for (const achado of lido.matchAll(PSEUDONIMO)) {
    achadas.push({ de: achado.index, ate: achado.index + achado[0].length, rotulo: CPF_PUBLICO });
  }
  for (const achado of lido.matchAll(SEQUENCIA)) {
    const digitos = achado[0].replace(/[^0-9]/g, "").length;
    if (digitos < MINIMO_DE_DIGITOS) continue;
    achadas.push({ de: achado.index, ate: achado.index + achado[0].length, rotulo: rotuloDe(digitos) });
  }
  achadas.sort((a, b) => a.de - b.de);

  const faixas: Faixa[] = [];
  for (const { de, ate, rotulo } of achadas) {
    const comeca = inicio[de];
    const termina = fim[ate - 1];
    if (comeca === undefined || termina === undefined) continue;
    const anterior = faixas.at(-1);
    // Pseudônimo e sequência no mesmo lugar: um trecho só, com o rótulo de quem começa antes.
    if (anterior && comeca < anterior.ate) anterior.ate = Math.max(anterior.ate, termina);
    else faixas.push({ de: comeca, ate: termina, rotulo });
  }
  return faixas;
}

/** Há no texto, como ele é lido, CPF, CNPJ, número longo ou pseudônimo de CPF. */
export function temNumero(texto: string, leitura?: Leitura): boolean {
  return faixasDeNumero(texto, leitura).length > 0;
}

/** O texto com o rótulo de cada faixa no lugar dela. As faixas vêm em ordem, sem sobreposição. */
export function comRotulos(texto: string, faixas: Faixa[]): string {
  if (faixas.length === 0) return texto;
  let saida = "";
  let posicao = 0;
  for (const { de, ate, rotulo } of faixas) {
    saida += texto.slice(posicao, de) + rotulo;
    posicao = ate;
  }
  return saida + texto.slice(posicao);
}

/**
 * O texto com `[CPF]`, `[CNPJ]` ou `[número]` no lugar de cada sequência de 11 dígitos ou mais e
 * de cada pseudônimo de CPF. Sem nenhum deles, é o mesmo texto, caractere por caractere.
 */
export function semNumero(texto: string, leitura?: Leitura): string {
  return comRotulos(texto, faixasDeNumero(texto, leitura));
}
