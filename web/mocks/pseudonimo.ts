/**
 * A pseudonimização da pergunta, como a API faz antes de abrir o turno (`pseudonimizar_texto`):
 * cada CPF válido vira `<cpf:HEX64>`, com ou sem pontuação, e o mesmo CPF dá sempre o mesmo token.
 * Número com cara de CPF e dígito verificador errado não é CPF e fica como veio.
 *
 * Não há chave real aqui: a chave é sorteada a cada instância do mock e nunca sai da memória. O
 * token é estável enquanto a instância vive, e dele não se volta ao número.
 */
import { createHmac, randomBytes } from "node:crypto";

/** Tokens já gerados e hashes hexadecimais longos: nunca são CPF, e ficam como estão. */
const PROTEGIDO = /(<cpf:[0-9a-f]{64}>|(?<![0-9a-z])[0-9a-f]{32,}(?![0-9a-z]))/i;
const CPF = /(?<![0-9])[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{2}(?![0-9])/g;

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

export function criarPseudonimizador(): (texto: string) => string {
  const chave = randomBytes(32);
  const trocar = (achado: string) => {
    const digitos = achado.replace(/[^0-9]/g, "");
    if (!cpfValido(digitos)) return achado;
    return `<cpf:${createHmac("sha256", chave).update(`cpf:${digitos}`).digest("hex")}>`;
  };
  return (texto) => {
    // Como na API: compatibilidade Unicode primeiro, para o dígito de largura total também contar.
    const normal = texto.normalize("NFKC");
    if (!/[0-9]/.test(normal)) return normal;
    return normal
      .split(PROTEGIDO)
      .map((parte, n) => (n % 2 === 1 ? parte : parte.replace(CPF, trocar)))
      .join("");
  };
}
