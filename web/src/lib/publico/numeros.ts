/**
 * A barreira de dado pessoal em número das páginas públicas: CPF, CNPJ e qualquer número longo.
 * A API já entrega o link público sem eles; isto é o que o web faz por conta própria antes de
 * mostrar qualquer texto a quem não tem sessão. A regra é a mesma da API (#193), e os casos de
 * teste são os mesmos nos dois lados: `data/seed/privacidade/retrato_publico_casos.json`.
 *
 * A busca é feita no texto VISÍVEL normalizado, e não nas variações de formato:
 *
 * 1. Leitura, com o mapa de volta para o texto recebido. Cada caractere passa pela compatibilidade
 *    Unicode (NFKC), com os algarismos de qualquer escrita em ASCII. Sai o que não ocupa lugar na
 *    tela (largura zero, hífen invisível, marca combinante, caractere de controle). Toda sequência
 *    de espaços (espaço, tabulação, espaço que não quebra, espaço fino, preenchimento em branco,
 *    quebra de linha) vira um espaço só, que é como o navegador a mostra.
 * 2. Sequência: algarismos ligados por nada ou por até três separadores seguidos. Separador é
 *    QUALQUER caractere que não seja letra, algarismo nem vírgula: espaço, ponto, hífen, barra,
 *    parêntese, dois-pontos, asterisco, til, crase, aspas, sinal de mais, emoji (que é um, embora
 *    ocupe duas unidades do texto). Não há lista para furar. A letra corta, e a vírgula também: é
 *    ela que deixa o valor em reais em claro. A letra modificadora (ʼ, ˋ, ー) é sinal, e liga. Os
 *    dígitos verificadores não importam: um CPF digitado errado continua sendo dado pessoal.
 * 3. A marca que aparece como texto é transparente: dentro dela nada corta e nada conta no limite
 *    de três. Marca é a de HTML (`<b>`, `</b>`, `<br>`, o comentário `<!-- -->`), a entidade
 *    (`&nbsp;`) e o caractere em codificação de URL (`%2F`), com ou sem a barra de escape antes.
 *    `<b>529</b>.982.247-25` e `529%2E982%2E247%2D25` são um CPF. O algarismo escrito dentro da
 *    marca aparece na tela como qualquer outro, e conta: o número em um `title="…"` sai, e
 *    `529<982>247<b>25` e `529.982.247%25` também.
 * 4. Toda sequência com 11 dígitos ou mais sai inteira, do primeiro ao último algarismo, com o
 *    que houver no meio: 11 vira `[CPF]`, 14 vira `[CNPJ]`, e qualquer outro tamanho vira
 *    `[número]`. Um CPF seguido de um ano forma 15 dígitos e sai também. Com menos de 11 (data,
 *    ano, valor em reais, que a vírgula separa), fica como veio. O rótulo conta os algarismos de
 *    fora das marcas quando eles bastam (o `<h2>` no meio de um CPF não muda o rótulo).
 * 5. O texto é lido como está na tela e, se tem codificação de URL (`%2F` é barra) ou entidade de
 *    HTML (`&#46;` é ponto, com ou sem o ponto e vírgula), também com elas abertas, em qualquer
 *    ordem, até não haver leitura nova. Sai o que QUALQUER leitura achar, e nenhuma dispensa as
 *    outras: em `529.982.247%25` só a da tela vê o CPF, porque aberto o `%25` deixa de ter
 *    algarismo; em `529%252E982%252E247-25`, codificado duas vezes, só a aberta vê; e
 *    `cpf%3A9f2c…` só aberto é um pseudônimo. O sinal que a tela mostra onde não há caractere é
 *    lido como sinal e também como nada. O principal é o de substituição (U+FFFD), que o markdown
 *    põe no lugar do controle escrito em código: `c&#1;pf:` chega aqui com um entre o "c" e o
 *    "pf:". Se as leituras passam do limite, não dá para dizer o que há ali, e o texto sai inteiro.
 * 6. A regra é reaplicada ao resultado até não achar mais nada: a troca que veio de uma leitura
 *    pode deixar o rótulo ao lado de um algarismo que só outra liga.
 *
 * Sai também o pseudônimo que a API põe no lugar do CPF (`pseudonimo.ts`), procurado nas mesmas
 * leituras. E o que já chega trocado (`[CPF]`, `[CNPJ]`, `[número]`, o pseudônimo) continua valendo
 * por algarismo: o algarismo ligado a ele é o resto do mesmo número e sai junto, como `[número]`.
 * Assim a troca feita antes, em um pedaço só, não deixa o outro pedaço na tela. O resto do texto
 * não muda.
 * Vale só para o retrato público: na conversa, CNPJ e números aparecem como sempre.
 *
 * A sequência só é a sequência inteira se o texto for o texto inteiro. Por isso a regra é aplicada
 * UMA vez, ao texto visível completo de cada bloco, e nunca a um pedaço dele nem ao markdown ainda
 * não interpretado: trocar um pedaço antes parte o número, e o resto dele fica na tela.
 */
import { characterEntitiesLegacy } from "character-entities-legacy";
import { decodeNamedCharacterReference } from "decode-named-character-reference";
import { emAscii } from "@/lib/chat/cpf";
import { pseudonimosDe } from "@/lib/publico/pseudonimo";

/** O que a página pública mostra no lugar de cada número. São os mesmos textos da API. */
export const CPF_PUBLICO = "[CPF]";
export const CNPJ_PUBLICO = "[CNPJ]";
export const NUMERO_PUBLICO = "[número]";

/** A partir de quantos dígitos uma sequência sai. */
const MINIMO_DE_DIGITOS = 11;
/** Quantos separadores seguidos ainda ligam um algarismo ao seguinte. */
const MAXIMO_DE_SEPARADORES = 3;
/** Quantas leituras um texto pode ter, com a do texto recebido e as que abrem o que está codificado. */
const MAXIMO_DE_LEITURAS = 32;
/** Quantas vezes a regra é reaplicada ao resultado. */
const MAXIMO_DE_VOLTAS = 5;

/**
 * Não ocupam lugar na tela: formatação invisível, marcas que se combinam com a letra anterior e
 * caracteres de controle. Tabulação e quebra de linha são controle e ficam: valem como espaço.
 */
const INVISIVEL = /(?![\t\n\v\f\r])[\p{Cf}\p{Mn}\p{Me}\p{Cc}]/u;
/**
 * O sinal que a tela mostra onde não há caractere: o de substituição, que o markdown põe no lugar do
 * controle escrito em código, e o código sem caractere. É lido como sinal e também como nada.
 */
const SEM_CARACTERE = /[\p{Cs}\p{Co}\p{Cn}\ufffd]/u;
/** Espaço de qualquer largura, e o que ocupa lugar sem mostrar nada (preenchimento, braille vazio). */
const ESPACO = /[\s\p{Zs}\u115f\u1160\u2800\u3164\uffa0]/u;
/** A letra, que corta a sequência. A letra modificadora (ʼ, ˋ, ー) é sinal, e fica de fora. */
const LETRA = /[\p{Lu}\p{Ll}\p{Lt}\p{Lo}]/u;

/** O rótulo que já está no lugar de um número, posto pela API ou por quem veio antes. */
const ROTULO = /\[(?:CPF|CNPJ|n[uú]mero)\]/gi;
/**
 * A marca de HTML escrita como texto, a partir de um ponto do texto: `<` sem espaço logo depois,
 * até o `>`. `a < b` não é marca, e o pseudônimo `<cpf:…>` é pseudônimo.
 */
const MARCA_AQUI = /<(?!cpf:)[^\s<>][^<>]*>/iy;
/** A entidade escrita como texto (`&nbsp;`, `&#46;`), a partir de um ponto do texto. */
const ENTIDADE_AQUI = /&#?[0-9a-z]{1,32};/iy;
/** O byte em codificação de URL escrito como texto (`%2E`), a partir de um ponto do texto. */
const BYTE_AQUI = /%[0-9a-f]{2}/iy;
/** As formas de marca, pelo sinal com que cada uma começa. */
const MARCAS: Record<string, RegExp> = { "<": MARCA_AQUI, "&": ENTIDADE_AQUI, "%": BYTE_AQUI };
/**
 * Os nomes de entidade que o HTML aceita também sem o ponto e vírgula, mesmo com mais texto logo
 * depois: `529&nbsp982`. Nenhum deles é o começo de outro: a ordem não importa.
 */
const ANTIGA = `&(?:${characterEntitiesLegacy.join("|")})`;
const ANTIGA_AQUI = new RegExp(`^${ANTIGA}`);
/**
 * As duas codificações que se abrem, com o sinal em que cada uma começa e as partes do texto que a
 * tem: o caractere codificado, ou um caractere comum. Em URL, o caractere tem de um a quatro bytes
 * (é como o UTF-8 os escreve), e o byte que sobra é uma parte sozinho. A entidade é lida como o
 * HTML a lê: em código, com ou sem o ponto e vírgula, ou pelo nome.
 */
const CODIFICACOES: [sinal: string, partes: RegExp][] = [
  [
    "%",
    /%[cd][0-9a-f]%[89ab][0-9a-f]|%e[0-9a-f](?:%[89ab][0-9a-f]){2}|%f[0-7](?:%[89ab][0-9a-f]){3}|%[0-9a-f]{2}|[^]/giu,
  ],
  ["&", new RegExp(`&#[0-9]+;?|&#x[0-9a-f]+;?|&[a-z][0-9a-z]{1,31};|${ANTIGA}|[^]`, "giu")],
];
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
 * As marcas escritas como texto: a de HTML, o comentário, a entidade e o byte em codificação de URL,
 * com a barra de escape de antes. Para cada ponto em que uma começa, onde ela termina. Um `<!--` tem
 * dois fins possíveis, o do comentário e o da marca comum: o primeiro é o que vale para o número.
 */
function marcasDe(lido: string): Map<number, number[]> {
  const marcas = new Map<number, number[]>();
  // Onde fecha o próximo comentário, ou -1 quando não há mais nenhum. Só avança: a procura não
  // recomeça a cada `<!--`, e só é feita quando há um. Feita aqui, antes do laço, o V8 a adiaria
  // para dentro dele, e o texto inteiro seria percorrido a cada caractere (ver `custo.test.ts`).
  let fecho = 0;
  for (let i = 0; i < lido.length; i += 1) {
    const forma = MARCAS[lido[i] ?? ""];
    if (forma === undefined) continue;
    const fins: number[] = [];
    if (fecho >= 0 && lido.startsWith("<!--", i)) {
      if (fecho < i + 4) fecho = lido.indexOf("-->", i + 4);
      if (fecho >= 0) fins.push(fecho + 3);
    }
    forma.lastIndex = i;
    const achada = forma.exec(lido);
    if (achada !== null) fins.push(i + achada[0].length);
    if (fins.length === 0) continue;
    marcas.set(i, fins);
    if (lido[i - 1] === "\\") marcas.set(i - 1, fins);
  }
  return marcas;
}

/** Onde o texto lido é marca. Ali nada corta a sequência e nada conta no limite de separadores. */
function dentroDe(marcas: Map<number, number[]>, tamanho: number): Uint8Array {
  const dentro = new Uint8Array(tamanho);
  for (let i = 0; i < tamanho;) {
    const ate = marcas.get(i)?.[0] ?? i;
    dentro.fill(1, i, ate);
    i = Math.max(ate, i + 1);
  }
  return dentro;
}

/**
 * O que uma parte representa. O byte que não forma caractere e o código que não existe viram o
 * sinal de substituição, como no navegador; a entidade de nome desconhecido fica como está.
 */
function aberta(parte: string): string {
  // Um caractere tem uma ou duas unidades. Com três ou mais, a parte está fechada.
  if (parte.length < 3) return parte;
  try {
    if (parte.startsWith("%")) return decodeURIComponent(parte);
    const nome = parte.slice(1).replace(";", "");
    if (nome.startsWith("#")) {
      return String.fromCodePoint(Number(/^#x/i.test(nome) ? `0${nome.slice(1)}` : nome.slice(1)));
    }
    const inteira = decodeNamedCharacterReference(nome);
    if (inteira) return inteira;
    // `&nbsp982;` não é um nome, mas começa por um dos que dispensam o ponto e vírgula.
    const antiga = ANTIGA_AQUI.exec(parte)?.[0] ?? "";
    return (decodeNamedCharacterReference(antiga.slice(1)) || antiga) + parte.slice(antiga.length);
  } catch {
    return "\ufffd";
  }
}

/** Um jeito de ler o texto, e de onde veio cada unidade dele: o trecho do texto recebido. */
interface Leitura {
  lido: string;
  inicio: number[];
  fim: number[];
}

/** A leitura com cada parte trocada pelo que ela mostra. As posições continuam as do texto recebido. */
function reler(leitura: Leitura, partes: Iterable<string>, mostra: (parte: string) => string): Leitura {
  // Os pedaços são juntados no fim: a leitura custa o tamanho do texto, e não o quadrado dele.
  const pedacos: string[] = [];
  const inicio: number[] = [];
  const fim: number[] = [];
  let posicao = 0;
  for (const parte of partes) {
    const depois = posicao + parte.length;
    const visto = mostra(parte);
    for (let i = 0; i < visto.length; i += 1) {
      inicio.push(leitura.inicio[posicao] ?? 0);
      fim.push(leitura.fim[depois - 1] ?? 0);
    }
    pedacos.push(visto);
    posicao = depois;
  }
  return { lido: pedacos.join(""), inicio, fim };
}

/** O texto como a tela o mostra: normalizado, sem o que é invisível, e com um espaço de cada vez. */
function naTela(leitura: Leitura): Leitura {
  let depoisDeEspaco = false;
  return reler(leitura, leitura.lido, (caractere) => {
    let visto = "";
    for (const parte of lidoDe(caractere)) {
      if (parte === " " && depoisDeEspaco) continue;
      depoisDeEspaco = parte === " ";
      visto += parte;
    }
    return visto;
  });
}

/**
 * As leituras de um texto: como a tela o mostra, com a codificação de URL e as entidades abertas, e
 * sem os sinais que estão no lugar do que não é caractere, em qualquer ordem, até não haver leitura
 * nova. O texto recebido também é aberto antes de ser normalizado: o caractere invisível separa
 * `&#58` do que vem depois. Null quando passam do limite.
 */
function leiturasDe(texto: string): Leitura[] | null {
  const unidades = Array.from({ length: texto.length }, (_, i) => i);
  const todas: Leitura[] = [{ lido: texto, inicio: unidades, fim: unidades.map((i) => i + 1) }];
  const vistas = new Set([texto]);
  const daTela: Leitura[] = [];
  // A lista cresce enquanto é percorrida: cada leitura nova também é aberta.
  for (const leitura of todas) {
    const normal = naTela(leitura);
    if (normal.lido === leitura.lido) daTela.push(leitura);
    const novas = [normal];
    for (const [sinal, partes] of CODIFICACOES) {
      if (leitura.lido.includes(sinal)) novas.push(reler(leitura, leitura.lido.match(partes) ?? [], aberta));
    }
    if (SEM_CARACTERE.test(leitura.lido)) {
      novas.push(reler(leitura, leitura.lido, (sinal) => (SEM_CARACTERE.test(sinal) ? "" : sinal)));
    }
    for (const nova of novas) {
      if (vistas.has(nova.lido)) continue;
      if (todas.length === MAXIMO_DE_LEITURAS) return null;
      vistas.add(nova.lido);
      todas.push(nova);
    }
  }
  return daTela;
}

/** O que uma leitura acha, com as posições do texto recebido. Os trechos podem se cobrir. */
function achadasEm({ lido, inicio, fim }: Leitura): Faixa[] {
  const marcas = marcasDe(lido);
  const marca = dentroDe(marcas, lido.length);
  // O rótulo sozinho fica como está; o pseudônimo vira o rótulo do CPF. Com algarismo ligado a ele,
  // o trecho achado ao fechar é maior e o cobre.
  const pseudonimos = pseudonimosDe(lido, marcas);
  const achadas: Faixa[] = pseudonimos.map((trecho) => ({ ...trecho, rotulo: CPF_PUBLICO }));
  /** Onde começa e onde termina o que já está no lugar de um número: continua valendo por ele. */
  const trocados = new Map(pseudonimos.map(({ de, ate }) => [de, ate]));
  for (const { 0: rotulo, index } of lido.matchAll(ROTULO)) trocados.set(index, index + rotulo.length);
  // A sequência aberta: do primeiro ao último algarismo (ou trocado) achado até aqui.
  let de = -1;
  let ate = -1;
  /** Os algarismos da sequência: todos, e só os de fora das marcas. */
  let todos = 0;
  let fora = 0;
  let temTrocado = false;
  /** Os separadores seguidos desde o último algarismo, fora das marcas. */
  let separadores = 0;
  const fechar = () => {
    if (de < 0) return;
    // Algarismo ligado ao que já foi trocado: é o resto do mesmo número, e sai junto.
    if (todos > 0 && temTrocado) achadas.push({ de, ate, rotulo: NUMERO_PUBLICO });
    else if (todos >= MINIMO_DE_DIGITOS) {
      achadas.push({ de, ate, rotulo: rotuloDe(fora >= MINIMO_DE_DIGITOS ? fora : todos) });
    }
    de = -1;
    todos = 0;
    fora = 0;
    temTrocado = false;
  };
  let i = 0;
  while (i < lido.length) {
    const caractere = String.fromCodePoint(lido.codePointAt(i) ?? 0);
    const fimDoTrocado = trocados.get(i);
    const depois = fimDoTrocado ?? i + caractere.length;
    if (fimDoTrocado !== undefined || (caractere >= "0" && caractere <= "9")) {
      if (de < 0) de = i;
      ate = depois;
      separadores = 0;
      if (fimDoTrocado !== undefined) temTrocado = true;
      else {
        todos += 1;
        if (marca[i] !== 1) fora += 1;
      }
    } else if (marca[i] === 1) {
      // Dentro da marca nada corta e nada conta.
    } else if (caractere === "," || LETRA.test(caractere)) fechar();
    else if (de >= 0 && (separadores += 1) > MAXIMO_DE_SEPARADORES) fechar();
    i = depois;
  }
  fechar();

  // De volta ao texto recebido.
  const faixas: Faixa[] = [];
  for (const achada of achadas) {
    const comeca = inicio[achada.de];
    const termina = fim[achada.ate - 1];
    if (comeca === undefined || termina === undefined) continue;
    faixas.push({ de: comeca, ate: termina, rotulo: achada.rotulo });
  }
  return faixas;
}

/**
 * A união do que as leituras acharam. Onde os trechos se cruzam sai um só, com o rótulo do mais
 * largo e, no empate, o da leitura mais aberta: em `529%20982%20247%2025` é ela que conta os 11
 * dígitos do CPF.
 */
function unidas(leituras: Leitura[]): Faixa[] {
  const uniao: Faixa[] = [];
  let largura = 0;
  // A ordenação é estável: com o mesmo começo, o da leitura mais aberta vem antes.
  const achadas = leituras.toReversed().flatMap(achadasEm);
  for (const faixa of achadas.sort((a, b) => a.de - b.de)) {
    const desta = faixa.ate - faixa.de;
    const ultima = uniao.at(-1);
    if (ultima === undefined || faixa.de >= ultima.ate) uniao.push(faixa);
    else {
      ultima.ate = Math.max(ultima.ate, faixa.ate);
      if (desta <= largura) continue;
      ultima.rotulo = faixa.rotulo;
    }
    largura = desta;
  }
  return uniao;
}

/**
 * Os trechos do texto que não podem aparecer em uma página pública: sequências de 11 dígitos ou
 * mais e pseudônimos de CPF, em qualquer das leituras. Em ordem, sem sobreposição, com as posições
 * do texto recebido (e não do texto normalizado).
 */
export function faixasDeNumero(texto: string): Faixa[] {
  const leituras = leiturasDe(texto);
  // Codificado mais vezes do que se lê: não dá para dizer o que há ali.
  if (leituras === null) return [{ de: 0, ate: texto.length, rotulo: NUMERO_PUBLICO }];
  return unidas(leituras);
}

/** Há no texto, como ele é lido, CPF, CNPJ, número longo ou pseudônimo de CPF. */
export function temNumero(texto: string): boolean {
  return faixasDeNumero(texto).length > 0;
}

/**
 * O texto já chegou com um rótulo no lugar de um número, à vista ou codificado. Vale também para o
 * que está codificado além do limite: não dá para dizer que não tem.
 */
export function temRotulo(texto: string): boolean {
  return leiturasDe(texto)?.some(({ lido }) => lido.search(ROTULO) >= 0) ?? true;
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

/** O que a regra deixa de uma linha da tela. */
export interface Limpa {
  texto: string;
  /** O que estava antes do texto entrou em um número longo, e também não pode aparecer. */
  semAntes: boolean;
}

/**
 * O texto já com os rótulos, com a regra reaplicada até não achar mais nada. `antes` é o que a
 * tela mostra na mesma linha, logo antes do texto e fora dele: o número do item de lista. Conta
 * para a sequência como qualquer algarismo.
 */
export function limparLinha(texto: string, antes = ""): Limpa {
  let limpo = texto;
  let fora = antes;
  for (let volta = 0; volta <= MAXIMO_DE_VOLTAS; volta += 1) {
    const faixas = faixasDeNumero(fora + limpo);
    if (faixas.length === 0) return { texto: limpo, semAntes: fora !== antes };
    const comeco = fora.length;
    limpo = comRotulos(
      limpo,
      faixas
        .filter((faixa) => faixa.ate > comeco)
        .map(({ de, ate, rotulo }) => ({ de: Math.max(0, de - comeco), ate: ate - comeco, rotulo })),
    );
    if (faixas.some((faixa) => faixa.de < comeco)) fora = "";
  }
  // Cada troca deixou outra por fazer, até o fim das voltas: o texto sai inteiro.
  return { texto: NUMERO_PUBLICO, semAntes: antes !== "" };
}

/**
 * O texto com `[CPF]`, `[CNPJ]` ou `[número]` no lugar de cada sequência de 11 dígitos ou mais e
 * de cada pseudônimo de CPF. Sem nenhum deles, é o mesmo texto, caractere por caractere.
 */
export const semNumero = (texto: string): string => limparLinha(texto).texto;
