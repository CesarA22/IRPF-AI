/**
 * O que fazer com cada erro de um turno.
 *
 * Todo erro que chega pelo stream pode ser reenviado com o MESMO `turno_id`: a API guarda a
 * pergunta com o estado `erro` e, no reenvio, responde de novo no mesmo lugar.
 */
import { ErroApi } from "@/lib/api/cliente";
import { EventoInvalido } from "./eventos";

/**
 * - `reenviar`: tentar de novo resolve (agora ou mais tarde);
 * - `entrar`: a sessão venceu, e só um novo login resolve;
 * - `nenhuma`: repetir o mesmo pedido dá o mesmo erro (conversa excluída, pergunta longa demais).
 */
export type SaidaDoErro = "reenviar" | "entrar" | "nenhuma";

export interface ErroDoTurno {
  /** O código da API (`llm_indisponivel`, `turno_divergente`, ...). */
  codigo: string;
  saida: SaidaDoErro;
  /** Espera pedida pela API no `Retry-After` (429), em segundos. */
  tentarEmSegundos: number | null;
}

/** O turno terminou no evento `error`. */
export function erroDoEvento(codigo: string): ErroDoTurno {
  return { codigo, saida: "reenviar", tentarEmSegundos: null };
}

/** Recusas em que repetir o pedido não adianta: a conversa não existe mais, ou o pedido é inválido. */
const SEM_SAIDA = new Set([404, 413, 422]);

/**
 * O erro do turno para uma falha anterior ao stream ou de leitura. Devolve null quando a falha
 * não é uma resposta da API (rede caiu): quem chama trata como conexão perdida.
 */
export function erroDaFalha(falha: unknown): ErroDoTurno | null {
  if (falha instanceof EventoInvalido) {
    return { codigo: "resposta_invalida", saida: "reenviar", tentarEmSegundos: null };
  }
  if (!(falha instanceof ErroApi)) return null;
  const saida = falha.status === 401 ? "entrar" : SEM_SAIDA.has(falha.status) ? "nenhuma" : "reenviar";
  return { codigo: falha.codigo, saida, tentarEmSegundos: falha.tentarEmSegundos };
}

/** O mesmo `turno_id` ainda está respondendo em outro stream: vale esperar e pedir de novo. */
export function turnoEmAndamento(falha: unknown): boolean {
  return falha instanceof ErroApi && falha.status === 409 && falha.codigo === "turno_em_andamento";
}

/**
 * `turno_divergente`: este `turno_id` já existe na conversa com outra pergunta. Reenviar com ele
 * nunca passa; a nova tentativa precisa de um id novo (e não duplica nada, porque a pergunta
 * guardada com o id antigo é outra).
 */
export function pedeOutroTurnoId(erro: ErroDoTurno): boolean {
  return erro.codigo === "turno_divergente";
}

/**
 * `conversa_existente`: o id gerado aqui para a conversa nova já existe na API com outro turno
 * inicial. Reenviar com ele nunca passa; a nova tentativa precisa de outro id de conversa.
 */
export function pedeOutraConversa(erro: ErroDoTurno): boolean {
  return erro.codigo === "conversa_existente";
}
