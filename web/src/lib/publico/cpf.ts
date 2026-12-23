/**
 * A barreira de CPF das páginas públicas. A API já entrega o link público sem CPF; isto é o que o
 * web faz por conta própria antes de mostrar qualquer texto a quem não tem sessão.
 *
 * A busca é feita no texto como a pessoa o lê: sem o que não ocupa lugar na tela (caractere de
 * largura zero, hífen invisível, marca combinante, caractere de controle), com os algarismos de
 * qualquer escrita em ASCII, com qualquer traço valendo como hífen e com o preenchimento em branco
 * valendo como espaço. Ela acha o CPF válido, com ou sem pontuação, e o pseudônimo que a API põe
 * no lugar dele. O resto do texto não muda.
 */
import { cpfsEm, emAscii } from "@/lib/chat/cpf";

/** O que a página pública mostra no lugar de um CPF. É o que a API também usa. */
export const CPF_PUBLICO = "[CPF]";

/**
 * Não ocupam lugar na tela: formatação invisível, marcas que se combinam com a letra anterior e
 * caracteres de controle. Tabulação e quebra de linha são controle e ficam: valem como espaço.
 */
const INVISIVEL = /(?![\t\n\v\f\r])[\p{Cf}\p{Mn}\p{Me}\p{Cc}]/u;
const TRACO = /\p{Pd}/u;
/** Ocupam lugar e não mostram nada (preenchimento coreano, braille vazio): lidos como espaço. */
const EM_BRANCO = /[\u115f\u1160\u2800\u3164\uffa0]/;
/**
 * O pseudônimo do CPF (`<cpf:…>`), inteiro ou só com o miolo. No markdown os delimitadores podem
 * vir como entidade (`&lt;` e `&gt;`): saem junto.
 */
const PSEUDONIMO = /(?:<|&lt;)cpf:[^<>\s&]*(?:>|&gt;)|cpf:[0-9a-f]{8,}/gi;
/** Sem algarismo, sem "cpf:" e sem caractere fora do ASCII, não há o que procurar. */
const podeTer = (texto: string): boolean => /[0-9]|cpf:/i.test(texto) || /\P{ASCII}/u.test(texto);

/** O caractere como é lido. Vazio quando não aparece na tela. */
function lidoDe(caractere: string): string {
  if (INVISIVEL.test(caractere)) return "";
  if (caractere.charCodeAt(0) < 128) return caractere;
  if (TRACO.test(caractere)) return "-";
  if (EM_BRANCO.test(caractere)) return " ";
  return emAscii(caractere);
}

/**
 * Onde estão, no texto, os CPFs e os pseudônimos de CPF: início e fim de cada trecho, em ordem e
 * sem sobreposição. As posições são do texto recebido, e não do texto normalizado.
 */
export function faixasDeCpf(texto: string): [number, number][] {
  if (!podeTer(texto)) return [];
  // O texto como é lido, e de onde veio cada caractere dele.
  let lido = "";
  const inicio: number[] = [];
  const fim: number[] = [];
  let posicao = 0;
  for (const caractere of texto) {
    const depois = posicao + caractere.length;
    const visto = lidoDe(caractere);
    for (let i = 0; i < visto.length; i += 1) {
      inicio.push(posicao);
      fim.push(depois);
    }
    lido += visto;
    posicao = depois;
  }

  const achadas = [
    ...[...lido.matchAll(PSEUDONIMO)].map((achado): [number, number] => [
      achado.index,
      achado.index + achado[0].length,
    ]),
    ...cpfsEm(lido),
  ].sort((a, b) => a[0] - b[0]);

  const faixas: [number, number][] = [];
  for (const [de, ate] of achadas) {
    const comeca = inicio[de];
    const termina = fim[ate - 1];
    if (comeca === undefined || termina === undefined) continue;
    const anterior = faixas.at(-1);
    if (anterior && comeca <= anterior[1]) anterior[1] = Math.max(anterior[1], termina);
    else faixas.push([comeca, termina]);
  }
  return faixas;
}

/** Há CPF ou pseudônimo de CPF no texto, como ele é lido. */
export function temCpf(texto: string): boolean {
  return faixasDeCpf(texto).length > 0;
}

/**
 * O texto com `[CPF]` no lugar de cada CPF e de cada pseudônimo de CPF. Sem nenhum dos dois, é o
 * mesmo texto, caractere por caractere.
 */
export function semCpf(texto: string): string {
  const faixas = faixasDeCpf(texto);
  if (faixas.length === 0) return texto;
  let saida = "";
  let posicao = 0;
  for (const [de, ate] of faixas) {
    saida += texto.slice(posicao, de) + CPF_PUBLICO;
    posicao = ate;
  }
  return saida + texto.slice(posicao);
}
