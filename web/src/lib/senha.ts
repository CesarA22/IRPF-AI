/**
 * A política de senha das contas (ADR 0015), conferida antes do envio. Espelha `conferir_politica`, em
 * `core/senha.py`, menos a senha comum: a lista é da API, que confere tudo de novo e tem a última palavra.
 *
 * Os casos de `src/test/politica-de-senha.casos.json` são os mesmos dos dois lados.
 */
import { valorDoDigito } from "./chat/cpf.ts";

export const SENHA_MINIMA = 15;
export const SENHA_MAXIMA = 128;
/** O que precisa sobrar sem os espaços, os invisíveis, os acentos e os separadores. */
export const MINIMO_UTIL = 8;
/** A partir deste tamanho, a parte do nome ou do login não pode estar na senha. */
const DERIVADO_MINIMO = 6;

export type RecusaDaSenha =
  | "senha_longa"
  | "senha_curta"
  | "senha_igual_usuario"
  | "senha_igual_temporaria"
  | "senha_igual_atual"
  /** Tem um caractere de controle, sem uso no Unicode ou pela metade: a API nem a lê. */
  | "validation_error";

export interface DaConta {
  usuario: string;
  nome: string;
  /** A que o administrador deu, na troca obrigatória. */
  temporaria?: string;
  /** A de agora, na troca que a própria pessoa pede. */
  atual?: string;
}

const NAO_LEGIVEL = /[\p{Cc}\p{Cn}\p{Cs}]/u;
const MARCAS = /\p{M}/gu;
const NAO_CONTA = /[\s\p{Cf}\p{Pd}._'’`]/gu;

const tamanho = (texto: string) => [...texto].length;
/** Como a API mede: em caracteres inteiros, depois da normalização. */
export const tamanhoDaSenha = (senha: string) => tamanho(senha.normalize("NFKC"));

/** Os algarismos de qualquer escrita, pelo valor, e só então a normalização: "⑴" é 1, e não "(1)". */
const normalizar = (texto: string) =>
  texto.replace(/\P{ASCII}/gu, (c) => String(valorDoDigito(c) ?? c)).normalize("NFKC");

/**
 * Sem maiúsculas, como o `casefold` do Python: "ß" é "ss", o sigma do fim da palavra é o mesmo do meio, e o "ı"
 * do turco não é o "i".
 */
const semCaixa = (texto: string) =>
  texto.replace(/[^ı]+/g, (t) => t.toLowerCase().toUpperCase().toLowerCase()).replaceAll("ς", "σ");

/** A forma em que as senhas são comparadas. */
export const reduzir = (texto: string) =>
  semCaixa(normalizar(texto)).normalize("NFKD").replace(MARCAS, "").replace(NAO_CONTA, "");

/** As partes do nome ou do login. Só o espaço e a pontuação separam: o acento e o invisível, não. */
const partes = (texto: string) =>
  normalizar(texto)
    .normalize("NFKD")
    .replace(/[\p{M}\p{Cf}]/gu, "")
    .split(/[^\p{L}\p{N}]+/u)
    .map(reduzir);

/** Por que a API recusaria esta senha, ou null. A ordem é a dela: o motivo que a pessoa lê é o mesmo. */
export function recusaDaSenha(
  senha: string,
  { usuario, nome, temporaria, atual }: DaConta,
): RecusaDaSenha | null {
  const forma = senha.normalize("NFKC");
  if (tamanho(forma) > SENHA_MAXIMA) return "senha_longa";
  if (NAO_LEGIVEL.test(forma)) return "validation_error";
  const nova = reduzir(senha);
  const deAntes = [
    ["senha_igual_temporaria", temporaria && reduzir(temporaria)],
    ["senha_igual_atual", atual && reduzir(atual)],
  ] as const;
  const [login, inteiro] = [reduzir(usuario), reduzir(nome)];
  for (const [codigo, antiga] of deAntes) if (nova === antiga) return codigo;
  if (nova !== "" && (nova === login || nova === inteiro)) return "senha_igual_usuario";
  if (tamanho(forma) < SENHA_MINIMA || tamanho(nova) < MINIMO_UTIL) return "senha_curta";
  for (const [codigo, antiga] of deAntes) if (antiga && nova.includes(antiga)) return codigo;
  const derivados = [login, inteiro, ...partes(usuario), ...partes(nome)];
  const daConta =
    login.includes(nova) ||
    inteiro.includes(nova) ||
    derivados.some((parte) => tamanho(parte) >= DERIVADO_MINIMO && nova.includes(parte));
  return daConta ? "senha_igual_usuario" : null;
}
