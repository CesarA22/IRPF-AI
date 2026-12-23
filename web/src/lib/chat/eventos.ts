/**
 * Eventos do `POST /v1/chat` (ADR 0002, seção 1, e issue #60).
 *
 * Os nomes dos campos são os do contrato do agente, em inglês. O que entra no estado da tela é
 * só o que está tipado aqui. Desde o #137 a API manda o `done` no perfil público, sem metadado
 * interno (as consultas com o Cypher, o custo, as versões de prompt). A leitura continua copiando
 * campo a campo: se um `done` trouxer mais do que isso, nada passa daqui para o estado da tela
 * ou para o cache.
 */
import type { Afirmacao, Citacao, MotivoAbstencao, PassoVerificacao, Tabela } from "@/lib/api/tipos";
import type { BlocoSse } from "./sse";

/**
 * Etapas conhecidas hoje: `roteando`, `consultando_grafo`, `gerando`, `verificando`, `revisando`.
 * O tipo é `string` de propósito: uma etapa nova na API não pode quebrar este cliente.
 */
export interface EventoStatus {
  type: "status";
  stage: string;
  /** `ferramenta`, `text2cypher` ou `vetorial`, quando a rota já foi decidida. */
  route: string | null;
}

export interface EventoCitacoes {
  type: "citations";
  citations: Citacao[];
}

export interface EventoVerificacao {
  type: "verification";
  steps: PassoVerificacao[];
  confidence: number;
}

/** Um pedaço do texto da resposta. Só sai depois da verificação. */
export interface EventoToken {
  type: "token";
  text: string;
}

/** `provisional`: título de regra, que o definitivo (do modelo) pode trocar em seguida. */
export interface EventoTitulo {
  type: "title";
  title: string;
  provisional: boolean;
}

/** A resposta completa: o `done` basta para montar a mensagem, sem depender dos eventos anteriores. */
export interface ResultadoDaResposta {
  answer: string;
  claims: Afirmacao[];
  citations: Citacao[];
  tables: Tabela[];
  verification: PassoVerificacao[];
  confidence: number;
  /** null: o assistente respondeu. Preenchido: ele se absteve, e `answer` explica. */
  abstention_reason: MotivoAbstencao | null;
}

export interface EventoFim {
  type: "done";
  result: ResultadoDaResposta;
}

export interface EventoErro {
  type: "error";
  code: string;
  message: string;
}

export type EventoChat =
  EventoStatus | EventoCitacoes | EventoVerificacao | EventoToken | EventoTitulo | EventoFim | EventoErro;

/** O evento final de um turno: depois dele não vem mais nada. */
export function ehFinal(evento: EventoChat): evento is EventoFim | EventoErro {
  return evento.type === "done" || evento.type === "error";
}

/** O stream trouxe algo fora do contrato. A mensagem nunca repete o conteúdo recebido. */
export class EventoInvalido extends Error {
  constructor(motivo: string) {
    super(`Evento do chat fora do contrato: ${motivo}.`);
    this.name = "EventoInvalido";
  }
}

type Campos = Record<string, unknown>;

function objeto(valor: unknown, onde: string): Campos {
  if (typeof valor !== "object" || valor === null || Array.isArray(valor)) {
    throw new EventoInvalido(`${onde} não é um objeto`);
  }
  return valor as Campos;
}

function texto(campos: Campos, nome: string, { vazio = true } = {}): string {
  const valor = campos[nome];
  if (typeof valor !== "string" || (!vazio && valor === "")) throw new EventoInvalido(`${nome} não é texto`);
  return valor;
}

function textoOuNulo(campos: Campos, nome: string): string | null {
  const valor = campos[nome];
  if (valor === null || valor === undefined) return null;
  if (typeof valor !== "string") throw new EventoInvalido(`${nome} não é texto`);
  return valor;
}

function numero(campos: Campos, nome: string): number {
  const valor = campos[nome];
  if (typeof valor !== "number" || !Number.isFinite(valor)) throw new EventoInvalido(`${nome} não é número`);
  return valor;
}

/** A forma de cada item é a do contrato da API, que valida a própria saída antes de enviar. */
function lista<T>(campos: Campos, nome: string): T[] {
  const valor = campos[nome];
  if (!Array.isArray(valor)) throw new EventoInvalido(`${nome} não é uma lista`);
  return valor as T[];
}

/**
 * Converte um bloco do stream no evento tipado, copiando só os campos conhecidos.
 * Devolve null para um `type` que este cliente não conhece (a API pode ganhar eventos novos) e
 * lança `EventoInvalido` quando o conteúdo não é JSON ou um evento conhecido vem com forma errada.
 */
export function lerEvento(bloco: BlocoSse): EventoChat | null {
  let bruto: unknown;
  try {
    bruto = JSON.parse(bloco.dados);
  } catch {
    throw new EventoInvalido("o conteúdo não é JSON");
  }
  const campos = objeto(bruto, "o evento");
  const tipo = texto(campos, "type");

  switch (tipo) {
    case "status":
      return {
        type: "status",
        stage: texto(campos, "stage", { vazio: false }),
        route: textoOuNulo(campos, "route"),
      };
    case "token":
      return { type: "token", text: texto(campos, "text") };
    case "citations":
      return { type: "citations", citations: lista<Citacao>(campos, "citations") };
    case "verification":
      return {
        type: "verification",
        steps: lista<PassoVerificacao>(campos, "steps"),
        confidence: numero(campos, "confidence"),
      };
    case "title": {
      if (typeof campos.provisional !== "boolean") throw new EventoInvalido("provisional não é booleano");
      return {
        type: "title",
        title: texto(campos, "title", { vazio: false }),
        provisional: campos.provisional,
      };
    }
    case "error":
      return {
        type: "error",
        code: texto(campos, "code", { vazio: false }),
        message: texto(campos, "message"),
      };
    case "done": {
      const resultado = objeto(campos.result, "result");
      return {
        type: "done",
        result: {
          answer: texto(resultado, "answer"),
          claims: lista<Afirmacao>(resultado, "claims"),
          citations: lista<Citacao>(resultado, "citations"),
          tables: lista<Tabela>(resultado, "tables"),
          verification: lista<PassoVerificacao>(resultado, "verification"),
          confidence: numero(resultado, "confidence"),
          abstention_reason: textoOuNulo(resultado, "abstention_reason") as MotivoAbstencao | null,
        },
      };
    }
    default:
      return null;
  }
}
