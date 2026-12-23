/**
 * Onde há um CPF em um texto, pela mesma busca que a API faz antes de guardar uma pergunta
 * (`pseudonimizar_texto`): CPF válido, com ou sem pontuação, em qualquer escrita de algarismos.
 * Número com cara de CPF e dígito verificador errado não é CPF e fica como veio.
 *
 * A API troca cada CPF por um token (`<cpf:HEX64>`) que só ela sabe calcular. O navegador não tem
 * a chave. O que ele faz é não mostrar nem guardar o número enquanto a versão da API não chega
 * (`ocultarCpfs`).
 *
 * Este arquivo não importa nada e só usa sintaxe que o Node apaga: a API de mock
 * (`mocks/pseudonimo.ts`) faz a mesma busca e é executada direto pelo Node.
 */

/** Tokens já gerados e hashes hexadecimais longos: nunca são CPF, e ficam como estão. */
const PROTEGIDO = /(<cpf:[0-9a-f]{64}>|(?<![0-9a-z])[0-9a-f]{32,}(?![0-9a-z]))/i;
const CPF = /(?<![0-9])[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{2}(?![0-9])/g;

const DECIMAL = /\p{Nd}/u;

/**
 * Dígitos que não são decimais e que a normalização de compatibilidade não troca (etíopes,
 * circulados, dingbats, kharoshthi, rumi, brahmi): primeiro, último e o valor do primeiro.
 * Tirados dos dados Unicode que a API usa (`unicodedata.digit`).
 */
const OUTROS_DIGITOS: readonly (readonly [number, number, number])[] = [
  [0x1369, 0x1371, 1],
  [0x19da, 0x19da, 1],
  [0x24f5, 0x24fd, 1],
  [0x24ff, 0x24ff, 0],
  [0x2776, 0x277e, 1],
  [0x2780, 0x2788, 1],
  [0x278a, 0x2792, 1],
  [0x10a40, 0x10a43, 1],
  [0x10e60, 0x10e68, 1],
  [0x11052, 0x1105a, 1],
];

/** O valor do caractere como algarismo, em qualquer escrita. null se ele não é um algarismo. */
function valorDoDigito(caractere: string): number | null {
  const codigo = caractere.codePointAt(0) ?? 0;
  if (DECIMAL.test(caractere)) {
    // Os decimais de cada escrita ocupam dez posições seguidas, do zero ao nove (o Unicode garante).
    let zero = codigo;
    while (DECIMAL.test(String.fromCodePoint(zero - 1))) zero -= 1;
    return (codigo - zero) % 10;
  }
  const faixa = OUTROS_DIGITOS.find(([primeiro, ultimo]) => codigo >= primeiro && codigo <= ultimo);
  return faixa ? faixa[2] + codigo - faixa[0] : null;
}

/**
 * Como o `_ascii` da API: compatibilidade Unicode (NFKC) e, depois, os algarismos de qualquer
 * escrita em ASCII. Sem isso, um CPF com um único algarismo arábico-índico passaria em claro.
 */
export function emAscii(texto: string): string {
  if (!/\P{ASCII}/u.test(texto)) return texto;
  return texto.normalize("NFKC").replace(/\P{ASCII}/gu, (caractere) => {
    const valor = valorDoDigito(caractere);
    return valor === null ? caractere : String(valor);
  });
}

function digitoVerificador(base: string): string {
  const peso = base.length + 1;
  const soma = [...base].reduce((total, digito, i) => total + Number(digito) * (peso - i), 0);
  const resto = soma % 11;
  return resto < 2 ? "0" : String(11 - resto);
}

function cpfValido(digitos: string): boolean {
  if (digitos.length !== 11 || /^(.)\1{10}$/.test(digitos)) return false;
  const primeiro = digitoVerificador(digitos.slice(0, 9));
  return digitos.slice(9) === primeiro + digitoVerificador(digitos.slice(0, 9) + primeiro);
}

/**
 * Onde estão os CPFs válidos de um texto que já passou por `emAscii`: início e fim de cada um,
 * em ordem. Token já gerado e hash longo não contam.
 */
export function cpfsEm(normal: string): [number, number][] {
  if (!/[0-9]/.test(normal)) return [];
  const achados: [number, number][] = [];
  let base = 0;
  normal.split(PROTEGIDO).forEach((parte, n) => {
    if (n % 2 === 0) {
      for (const achado of parte.matchAll(CPF)) {
        if (cpfValido(achado[0].replace(/[^0-9]/g, ""))) {
          achados.push([base + achado.index, base + achado.index + achado[0].length]);
        }
      }
    }
    base += parte.length;
  });
  return achados;
}

/**
 * O texto como a API o guarda, com cada CPF válido trocado pelo que `substituto` devolver para
 * os onze dígitos dele. O resto do texto sai como a API o deixa (`emAscii`).
 */
export function trocarCpfs(texto: string, substituto: (digitos: string) => string): string {
  const normal = emAscii(texto);
  let saida = "";
  let posicao = 0;
  for (const [inicio, fim] of cpfsEm(normal)) {
    saida += normal.slice(posicao, inicio) + substituto(normal.slice(inicio, fim).replace(/[^0-9]/g, ""));
    posicao = fim;
  }
  return saida + normal.slice(posicao);
}

/** O que fica no lugar de um CPF no navegador. Tem a forma do token da API, sem o número. */
export const CPF_OCULTO = "<cpf:oculto>";

/** O texto sem nenhum CPF em claro: é o que pode ir para a tela e para o cache. */
export function ocultarCpfs(texto: string): string {
  return trocarCpfs(texto, () => CPF_OCULTO);
}
