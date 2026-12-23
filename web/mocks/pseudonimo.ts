/**
 * A pseudonimização da pergunta, como a API faz antes de abrir o turno (`pseudonimizar_texto`):
 * cada CPF válido vira `<cpf:HEX64>`, com ou sem pontuação, e o mesmo CPF dá sempre o mesmo token.
 * Número com cara de CPF e dígito verificador errado não é CPF e fica como veio.
 *
 * A busca do CPF é a mesma que o navegador usa para não mostrar o número (`src/lib/chat/cpf.ts`).
 *
 * Não há chave real aqui: a chave é sorteada a cada instância do mock e nunca sai da memória. O
 * token é estável enquanto a instância vive, e dele não se volta ao número.
 */
import { createHmac, randomBytes } from "node:crypto";
import { trocarCpfs } from "../src/lib/chat/cpf.ts";

export function criarPseudonimizador(): (texto: string) => string {
  const chave = randomBytes(32);
  const token = (digitos: string) =>
    `<cpf:${createHmac("sha256", chave).update(`cpf:${digitos}`).digest("hex")}>`;
  return (texto) => trocarCpfs(texto, token);
}
