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
 *    tela (largura zero, hífen invisível, marca combinante, caractere de controle). Toda
 *    sequência de espaços (espaço, tabulação, espaço que não quebra, espaço fino, preenchimento
 *    em branco, quebra de linha) vira um espaço só, que é como o navegador a mostra.
 * 2. Sequência: algarismos ligados por nada ou por até três separadores seguidos. Separador é
 *    QUALQUER caractere que não seja letra, algarismo nem vírgula: espaço, ponto, hífen, barra,
 *    parêntese, dois-pontos, asterisco, til, crase, aspas, sinal de mais. Não há lista para
 *    furar. A letra corta, e a vírgula também: é ela que deixa o valor em reais em claro. A
 *    letra modificadora (ʼ, ˋ, ー) é sinal, e liga. Os dígitos verificadores não importam: um
 *    CPF digitado errado continua sendo dado pessoal.
 * 3. A marca de HTML que aparece como texto (`<b>`, `</b>`, `<br>`, o comentário `<!-- -->`,
 *    a entidade `&nbsp;`, com ou sem a barra de escape antes) é transparente: dentro dela nada
 *    corta e nada conta no limite de três. `<b>529</b>.982.247-25` é um CPF. O algarismo
 *    escrito dentro da marca aparece na tela como qualquer outro, e conta: o número em um
 *    `title="…"` sai, e `529<982>247<b>25` também.
 * 4. Toda sequência com 11 dígitos ou mais sai inteira, do primeiro ao último algarismo, com o
 *    que houver no meio: 11 vira `[CPF]`, 14 vira `[CNPJ]`, e qualquer outro tamanho vira
 *    `[número]`. Um CPF seguido de um ano forma 15 dígitos e sai também. Com menos de 11 (data,
 *    ano, valor em reais, que a vírgula separa), fica como veio. O rótulo conta os algarismos de
 *    fora das marcas quando eles bastam (o `<h2>` no meio de um CPF não muda o rótulo).
 *
 * Sai também o pseudônimo que a API põe no lugar do CPF (`<cpf:…>`). E o que já chega trocado
 * (`[CPF]`, `[CNPJ]`, `[número]`, o pseudônimo) continua valendo por algarismo: o algarismo
 * ligado a ele é o resto do mesmo número e sai junto, como `[número]`. Assim a troca feita antes,
 * em um pedaço só, não deixa o outro pedaço na tela. O resto do texto não muda.
 * Vale só para o retrato público: na conversa, CNPJ e números aparecem como sempre.
 *
 * A sequência só é a sequência inteira se o texto for o texto inteiro. Por isso a regra é aplicada
 * UMA vez, ao texto visível completo de cada bloco, e nunca a um pedaço dele nem ao markdown ainda
 * não interpretado: trocar um pedaço antes parte o número, e o resto dele fica na tela.
 */
import { emAscii } from "@/lib/chat/cpf";

/** O que a página pública mostra no lugar de cada número. São os mesmos textos da API. */
export const CPF_PUBLICO = "[CPF]";
export const CNPJ_PUBLICO = "[CNPJ]";
export const NUMERO_PUBLICO = "[número]";

/** A partir de quantos dígitos uma sequência sai. */
const MINIMO_DE_DIGITOS = 11;
/** Quantos separadores seguidos ainda ligam um algarismo ao seguinte. */
const MAXIMO_DE_SEPARADORES = 3;

/**
 * Não ocupam lugar na tela: formatação invisível, marcas que se combinam com a letra anterior e
 * caracteres de controle. Tabulação e quebra de linha são controle e ficam: valem como espaço.
 */
const INVISIVEL = /(?![\t\n\v\f\r])[\p{Cf}\p{Mn}\p{Me}\p{Cc}]/u;
/** Espaço de qualquer largura, e o que ocupa lugar sem mostrar nada (preenchimento, braille vazio). */
const ESPACO = /[\s\p{Zs}\u115f\u1160\u2800\u3164\uffa0]/u;
/** A letra, que corta a sequência. A letra modificadora (ʼ, ˋ, ー) é sinal, e fica de fora. */
const LETRA = /[\p{Lu}\p{Ll}\p{Lt}\p{Lo}]/u;

/**
 * O pseudônimo do CPF (`<cpf:…>`), inteiro ou só com o miolo. No markdown os delimitadores podem
 * vir como entidade (`&lt;` e `&gt;`): saem junto.
 */
const PSEUDONIMO = "(?:<|&lt;)cpf:[^<>\\s&]*(?:>|&gt;)|cpf:[0-9a-f]{8,}";
/** O rótulo que já está no lugar de um número, posto pela API ou por quem veio antes. */
const ROTULO = "\\[(?:CPF|CNPJ|n[uú]mero)\\]";
/** O que já está no lugar de um número, a partir de um ponto do texto: continua valendo por ele. */
const TROCADO_AQUI = new RegExp(`${ROTULO}|${PSEUDONIMO}`, "iy");
/** Onde um rótulo ou um pseudônimo pode começar. */
const COMECO_DE_TROCADO = "[<&cC";
/**
 * A marca de HTML escrita como texto, a partir de um ponto do texto: `<` sem espaço logo depois,
 * até o `>`. `a < b` não é marca, e o pseudônimo `<cpf:…>` é pseudônimo.
 */
const MARCA_AQUI = /<(?!cpf:)[^\s<>][^<>]*>/iy;
/** A entidade escrita como texto (`&nbsp;`, `&#46;`), a partir de um ponto do texto. */
const ENTIDADE_AQUI = /&(?!lt;cpf:)#?[0-9a-z]{1,32};/iy;
/**
 * O texto que dispensa a leitura: só ASCII que aparece na tela e espaço comum, sem algarismo e sem
 * "cpf:". Esse texto é lido como está escrito, e nele não há o que procurar. Qualquer outro
 * caractere (de controle, invisível, de outra escrita) pode mudar o que a leitura vê: "c", um
 * caractere de controle e "pf:" são lidos como "cpf:". A triagem olha o texto como ele chega, e
 * por isso só descarta o que a leitura não mudaria.
 */
const podeTer = (texto: string): boolean => /[0-9]|cpf:|[^\t\n\v\f\r\x20-\x7e]/i.test(texto);

/** Um caractere já normalizado, como é lido. Vazio quando não aparece na tela. */
function simples(caractere: string): string {
  if (INVISIVEL.test(caractere)) return "";
  if (ESPACO.test(caractere)) return " ";
  return caractere;
}

/**
 * O caractere como é lido. A compatibilidade Unicode vem primeiro, e pode abrir um caractere em
 * vários (as reticências viram três pontos, a fração vira algarismo, barra e algarismo).
 */
function lidoDe(caractere: string): string {
  if (caractere.charCodeAt(0) < 128) return simples(caractere);
  let lido = "";
  for (const parte of emAscii(caractere)) lido += simples(parte);
  return lido;
}

/** O texto não mostra nada: é vazio, ou só tem espaço e caractere que não aparece. */
export function emBranco(texto: string): boolean {
  for (const caractere of texto) if (lidoDe(caractere).trim() !== "") return false;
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
 * Onde o texto lido é marca de HTML escrita como texto: a marca, o comentário e a entidade, com a
 * barra de escape de antes. Ali nada corta a sequência e nada conta no limite de separadores.
 */
function marcasDe(lido: string): Uint8Array {
  const marca = new Uint8Array(lido.length);
  // Depois do primeiro comentário que não fecha, nenhum outro fecha: não se procura de novo.
  let comentarioFecha = true;
  for (let i = 0; i < lido.length; i += 1) {
    const sinal = lido[i];
    if (sinal !== "<" && sinal !== "&") continue;
    let ate = -1;
    if (comentarioFecha && lido.startsWith("<!--", i)) {
      const fim = lido.indexOf("-->", i + 4);
      if (fim < 0) comentarioFecha = false;
      else ate = fim + 3;
    }
    if (ate < 0) {
      const forma = sinal === "<" ? MARCA_AQUI : ENTIDADE_AQUI;
      forma.lastIndex = i;
      const achado = forma.exec(lido);
      if (achado === null) continue;
      ate = i + achado[0].length;
    }
    marca.fill(1, lido[i - 1] === "\\" ? i - 1 : i, ate);
    i = ate - 1;
  }
  return marca;
}

/** O tamanho do rótulo ou do pseudônimo que começa neste ponto do texto lido. Zero se não há. */
function trocadoEm(lido: string, posicao: number): number {
  if (!COMECO_DE_TROCADO.includes(lido[posicao] ?? "")) return 0;
  TROCADO_AQUI.lastIndex = posicao;
  return TROCADO_AQUI.exec(lido)?.[0].length ?? 0;
}

/**
 * Os trechos do texto que não podem aparecer em uma página pública: sequências de 11 dígitos ou
 * mais e pseudônimos de CPF. Em ordem, sem sobreposição, com as posições do texto recebido (e não
 * do texto normalizado).
 */
export function faixasDeNumero(texto: string): Faixa[] {
  if (!podeTer(texto)) return [];
  // O texto como é lido, e de onde veio cada caractere dele. Os pedaços são juntados no fim: a
  // leitura custa o tamanho do texto, e não o quadrado dele.
  const pedacos: string[] = [];
  const inicio: number[] = [];
  const fim: number[] = [];
  let posicao = 0;
  let depoisDeEspaco = false;
  for (const caractere of texto) {
    const depois = posicao + caractere.length;
    for (const visto of lidoDe(caractere)) {
      // Uma sequência de espaços é lida como um espaço só.
      if (visto === " " && depoisDeEspaco) continue;
      depoisDeEspaco = visto === " ";
      for (let i = 0; i < visto.length; i += 1) {
        inicio.push(posicao);
        fim.push(depois);
      }
      pedacos.push(visto);
    }
    posicao = depois;
  }
  const lido = pedacos.join("");
  const marca = marcasDe(lido);

  const achadas: Faixa[] = [];
  // A sequência aberta: do primeiro ao último algarismo (ou trocado) achado até aqui.
  let de = -1;
  let ate = -1;
  /** Os algarismos da sequência: todos, e só os de fora das marcas. */
  let todos = 0;
  let fora = 0;
  let temTrocado = false;
  let pseudonimos: Faixa[] = [];
  /** Os separadores seguidos desde o último algarismo, fora das marcas. */
  let separadores = 0;
  const fechar = () => {
    if (de < 0) return;
    // Algarismo ligado ao que já foi trocado: é o resto do mesmo número, e sai junto.
    if (todos > 0 && temTrocado) achadas.push({ de, ate, rotulo: NUMERO_PUBLICO });
    else if (todos >= MINIMO_DE_DIGITOS) {
      achadas.push({ de, ate, rotulo: rotuloDe(fora >= MINIMO_DE_DIGITOS ? fora : todos) });
    }
    // Só o que já estava trocado. O rótulo fica como está; o pseudônimo vira o rótulo do CPF.
    else achadas.push(...pseudonimos);
    de = -1;
    todos = 0;
    fora = 0;
    temTrocado = false;
    pseudonimos = [];
  };
  let i = 0;
  while (i < lido.length) {
    const caractere = String.fromCodePoint(lido.codePointAt(i) ?? 0);
    const trocado = trocadoEm(lido, i);
    const depois = i + (trocado || caractere.length);
    if (trocado > 0 || (caractere >= "0" && caractere <= "9")) {
      if (de < 0) de = i;
      ate = depois;
      separadores = 0;
      if (trocado === 0) {
        todos += 1;
        if (marca[i] !== 1) fora += 1;
      } else {
        temTrocado = true;
        if (lido[i] !== "[") pseudonimos.push({ de: i, ate: depois, rotulo: CPF_PUBLICO });
      }
    } else if (marca[i] === 1) {
      // Dentro da marca nada corta e nada conta.
    } else if (caractere === "," || LETRA.test(caractere)) fechar();
    else if (de >= 0 && (separadores += 1) > MAXIMO_DE_SEPARADORES) fechar();
    i = depois;
  }
  fechar();

  // De volta ao texto recebido. Os achados já vêm em ordem e não se sobrepõem.
  const faixas: Faixa[] = [];
  for (const achada of achadas) {
    const comeca = inicio[achada.de];
    const termina = fim[achada.ate - 1];
    if (comeca === undefined || termina === undefined) continue;
    faixas.push({ de: comeca, ate: termina, rotulo: achada.rotulo });
  }
  return faixas;
}

/** Há no texto, como ele é lido, CPF, CNPJ, número longo ou pseudônimo de CPF. */
export function temNumero(texto: string): boolean {
  return faixasDeNumero(texto).length > 0;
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
export function semNumero(texto: string): string {
  return comRotulos(texto, faixasDeNumero(texto));
}
