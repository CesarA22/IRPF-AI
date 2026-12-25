/**
 * O pseudônimo que a API põe no lugar do CPF, procurado no texto que uma página pública vai mostrar:
 * `<cpf:…>`, com qualquer miolo, ou só `cpf:` e o miolo, que são quatro hexadecimais ou mais.
 *
 * As partes dele (cada letra, os dois-pontos, cada hexadecimal) se ligam como os algarismos de um
 * número: por nada ou por até três separadores, com a marca escrita como texto transparente. A
 * diferença é que a marca pode ter uma parte do pseudônimo dentro (`<a title="cpf:9f2c…">`) ou estar
 * no meio dele (`cpf:9f2c<i>9f2c…</i>`), e as duas coisas acontecem no mesmo texto. Por isso cada
 * marca é tentada dos dois jeitos, saltada e lida, e basta um caminho que complete o pseudônimo.
 */

/** Um trecho do texto, de uma posição até antes da outra. */
export interface Trecho {
  de: number;
  ate: number;
}

/** Quantos separadores seguidos ainda ligam uma parte à seguinte. */
const MAXIMO_DE_SEPARADORES = 3;
/** O que não é letra de "a" a "z", algarismo nem vírgula. */
const SEPARADOR = /[^0-9a-z,]/i;

const HEXADECIMAL = /[0-9a-f]/i;
/** Depois do `<`: o prefixo e, no último passo, o que vier até o `>`. */
const COM_DELIMITADOR = [/c/i, /p/i, /f/i, /:/, /[^<>]/];
/** Depois do "c" que vem solto: o resto do prefixo e quatro hexadecimais. */
const SOLTO = [/p/i, /f/i, /:/, HEXADECIMAL, HEXADECIMAL, HEXADECIMAL, HEXADECIMAL];
/** O que se espera em cada passo, nas duas formas. O último aceita quantos hexadecimais houver. */
const PASSOS = [...COM_DELIMITADOR, ...SOLTO, HEXADECIMAL];
const DENTRO = COM_DELIMITADOR.length - 1;
const DEPOIS_DO_C = COM_DELIMITADOR.length;
const QUARTO_HEXADECIMAL = PASSOS.length - 2;
const DO_QUINTO_EM_DIANTE = PASSOS.length - 1;

/**
 * O miolo pode terminar nesta posição. "CPF: de acordo" não é um pseudônimo: com uma letra colada no
 * fim, o que parece miolo é uma palavra. Oito hexadecimais seguidos já não são, com ou sem ela.
 */
const terminaEm = (lido: string, posicao: number): boolean =>
  !/[0-9a-z]/i.test(lido[posicao] ?? "") || /^[0-9a-f]{8}$/i.test(lido.slice(posicao - 8, posicao));

/**
 * Onde há pseudônimo no texto lido, dadas as marcas dele (onde cada uma começa e onde pode
 * terminar). Os trechos podem se cruzar: o "c" de um também é hexadecimal do que vem colado antes.
 *
 * Cada ponto do texto é visitado uma vez por passo e por número de separadores: quem passou por ali
 * antes começou antes, e o trecho dele cobre o de quem chega depois. O custo cresce com o tamanho do
 * texto, o que uma expressão regular com a marca opcional em cada ponto não garante.
 */
export function pseudonimosDe(lido: string, marcas: ReadonlyMap<number, readonly number[]>): Trecho[] {
  const achados: Trecho[] = [];
  // Os dois-pontos são uma das partes: sem eles no texto não há o que procurar.
  if (!lido.includes(":")) return achados;
  const vistos = new Uint8Array(lido.length * PASSOS.length);
  /** Onde fecha o último pseudônimo com delimitador: o miolo completo termina ali, e não vai além. */
  let fecho = -1;
  for (let de = 0; de < lido.length; de += 1) {
    const comDelimitador = lido[de] === "<";
    if (!comDelimitador && !/c/i.test(lido[de] ?? "")) continue;
    let ate = 0;
    const porVer = [{ i: de + 1, passo: comDelimitador ? 0 : DEPOIS_DO_C, separadores: 0 }];
    for (let ponto = porVer.pop(); ponto !== undefined; ponto = porVer.pop()) {
      const { i, passo, separadores } = ponto;
      const estado = i * PASSOS.length + passo;
      const visto = vistos[estado];
      // Depois do fim do texto não há estado.
      if (visto === undefined || (visto & (1 << separadores)) !== 0) continue;
      vistos[estado] = visto | (1 << separadores);

      for (const fim of marcas.get(i) ?? []) porVer.push({ i: fim, passo, separadores });
      const caractere = String.fromCodePoint(lido.codePointAt(i) ?? 0);
      const depois = i + caractere.length;
      if (PASSOS[passo]?.test(caractere)) {
        if (passo >= QUARTO_HEXADECIMAL && terminaEm(lido, depois)) ate = Math.max(ate, depois);
        const seguinte = passo === DENTRO ? DENTRO : Math.min(passo + 1, DO_QUINTO_EM_DIANTE);
        porVer.push({ i: depois, passo: seguinte, separadores: 0 });
      } else if (passo === DENTRO && caractere === ">") {
        ate = Math.max(ate, depois);
        fecho = i;
      }
      if (passo === DENTRO || (passo === DO_QUINTO_EM_DIANTE && i === fecho)) continue;
      if (separadores < MAXIMO_DE_SEPARADORES && SEPARADOR.test(caractere)) {
        porVer.push({ i: depois, passo, separadores: separadores + 1 });
      }
    }
    if (ate > 0) achados.push({ de, ate });
  }
  return achados;
}
