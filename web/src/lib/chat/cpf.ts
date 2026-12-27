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

/**
 * Tokens já gerados e hashes hexadecimais longos: nunca são CPF, e ficam como estão. Sem distinguir
 * maiúsculas, o Python conta `İ` e `ı` entre as letras de "a" a "z", e o JavaScript não.
 */
const PROTEGIDO = /(<cpf:[0-9a-f]{64}>|(?<![0-9a-zİı])[0-9a-f]{32,}(?![0-9a-zİı]))/i;
/**
 * O `\s` do JavaScript mais os espaços que só o Python conta: U+001C a U+001F e U+0085. O U+FEFF, que só o
 * JavaScript conta, fica: mascarar a mais é o lado certo.
 */
const SEPARADOR = String.raw`[.\s\x1c-\x1f\x85/-]?`;
const CPF = new RegExp(
  `(?<![0-9])[0-9]{3}${SEPARADOR}[0-9]{3}${SEPARADOR}[0-9]{3}${SEPARADOR}[0-9]{2}(?![0-9])`,
  "g",
);

/** Onze ou mais dígitos, com ou sem separador: a API recusa como nome, login ou id, na dúvida. */
export const PARECE_DOCUMENTO = /[0-9](?:[./_\s-]?[0-9]){10,}/;

const DECIMAL = /\p{Nd}/u;

/**
 * Dígitos que não são decimais (os de cima e de baixo da linha, circulados, entre parênteses, com ponto ou
 * vírgula, etíopes, kharoshthi, rumi, brahmi): primeiro, último e o valor do primeiro. Tirados dos dados
 * Unicode que a API usa (`unicodedata.digit`).
 */
const OUTROS_DIGITOS: readonly (readonly [number, number, number])[] = [
  [0xb2, 0xb3, 2],
  [0xb9, 0xb9, 1],
  [0x1369, 0x1371, 1],
  [0x19da, 0x19da, 1],
  [0x2070, 0x2070, 0],
  [0x2074, 0x2079, 4],
  [0x2080, 0x2089, 0],
  [0x2460, 0x2468, 1],
  [0x2474, 0x247c, 1],
  [0x2488, 0x2490, 1],
  [0x24ea, 0x24ea, 0],
  [0x24f5, 0x24fd, 1],
  [0x24ff, 0x24ff, 0],
  [0x2776, 0x277e, 1],
  [0x2780, 0x2788, 1],
  [0x278a, 0x2792, 1],
  [0x10a40, 0x10a43, 1],
  [0x10e60, 0x10e68, 1],
  [0x11052, 0x1105a, 1],
  [0x1f100, 0x1f100, 0],
  [0x1f101, 0x1f10a, 0],
];

/** O valor do caractere como algarismo, em qualquer escrita. null se ele não é um algarismo. */
export function valorDoDigito(caractere: string): number | null {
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

/** Os CPFs válidos de um texto já em ASCII, fora dos trechos protegidos: de onde até onde, e os onze dígitos. */
function cpfsDe(normal: string): { de: number; ate: number; digitos: string }[] {
  let inicio = 0;
  return normal.split(PROTEGIDO).flatMap((parte, n) => {
    const daqui = inicio;
    inicio += parte.length;
    if (n % 2 === 1) return [];
    return [...parte.matchAll(CPF)]
      .map(({ 0: achado, index }) => {
        const de = daqui + index;
        return { de, ate: de + achado.length, digitos: achado.replace(/[^0-9]/g, "") };
      })
      .filter(({ digitos }) => cpfValido(digitos));
  });
}

/**
 * O texto como a API o guarda, com cada CPF válido trocado pelo que `substituto` devolver para
 * os onze dígitos dele. O resto do texto sai como a API o deixa (`emAscii`).
 */
export function trocarCpfs(texto: string, substituto: (digitos: string) => string): string {
  const normal = emAscii(texto);
  let saida = "";
  let lido = 0;
  for (const { de, ate, digitos } of cpfsDe(normal)) {
    saida += normal.slice(lido, de) + substituto(digitos);
    lido = ate;
  }
  return saida + normal.slice(lido);
}

/** Um caractere e as marcas que o seguem: a normalização junta "a" e o acento solto em um só. */
const UNIDADE = /.\p{M}*/gsu;

/**
 * Como `trocarCpfs`, mas o resto do texto sai como veio: "1º" e "m²" não viram "1o" e "m2". A busca é a
 * mesma, no texto inteiro normalizado, e as unidades só levam cada posição de volta. A unidade que um CPF
 * divide com o texto sai normalizada, no que não é dele: "½" pode dar a um CPF o último algarismo, e ficam a
 * barra e o 2.
 */
export function trocarSoOsCpfs(texto: string, substituto: (digitos: string) => string): string {
  const normal = emAscii(texto);
  const achados = cpfsDe(normal);
  if (achados.length === 0) return texto;
  const unidades = texto.match(UNIDADE)!;
  const lidas = unidades.map(emAscii);
  // A sílaba coreana escrita em partes também se junta. Sem o caminho de volta, perde-se o formato, e só ele.
  if (lidas.join("") !== normal) return trocarCpfs(texto, substituto);
  /** O que entra no lugar de cada posição de um CPF: tudo na primeira, e nada nas outras. */
  const trocas = new Map<number, string>();
  for (const { de, ate, digitos } of achados)
    for (let i = de; i < ate; i += 1) trocas.set(i, i === de ? substituto(digitos) : "");
  let i = 0;
  return unidades
    .map((unidade, n) => {
      const partes = lidas[n]!.split("").map((parte) => ({ parte, troca: trocas.get(i++) }));
      const intacta = partes.every(({ troca }) => troca === undefined);
      return intacta ? unidade : partes.map(({ parte, troca }) => troca ?? parte).join("");
    })
    .join("");
}

/** O que fica no lugar de um CPF no navegador. Tem a forma do token da API, sem o número. */
export const CPF_OCULTO = "<cpf:oculto>";

/** O texto sem nenhum CPF em claro: é o que pode ir para a tela e para o cache. */
export function ocultarCpfs(texto: string): string {
  return trocarCpfs(texto, () => CPF_OCULTO);
}

/** O que a pessoa lê no lugar de um CPF: o mesmo texto do link público. */
export const CPF_NA_TELA = "[CPF]";

const TOKEN = /<cpf:(?:oculto|[0-9a-f]+)>/gi;

/**
 * O texto para a pessoa ler, com `[CPF]` no lugar de cada token. O da API tem 70 caracteres e só
 * serve a ela. Vale só para mostrar: o cache e os pedidos seguem com o texto como a API o deu.
 */
export function textoLegivel(texto: string): string {
  return texto.replace(TOKEN, CPF_NA_TELA);
}

/**
 * O nome de uma conversa para a pessoa ler. A API o guarda sem CPF; se um chegar em claro, ele também vira
 * `[CPF]`. O nome que a API deu continua como está no cache e nos pedidos.
 */
export function tituloLegivel(titulo: string): string {
  return trocarSoOsCpfs(textoLegivel(titulo), () => CPF_NA_TELA);
}
