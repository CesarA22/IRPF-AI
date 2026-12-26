/**
 * Abre um turno no `POST /v1/chat` e entrega os eventos do stream.
 *
 * O que a API decide antes do stream sai como `ErroApi`: sessão vencida (401), conversa
 * inexistente (404), o mesmo `turno_id` ainda em andamento ou usado com outra pergunta, ou o id
 * de uma conversa nova que já existe (409), e pedido inválido (422). Depois do 200, tudo vem
 * pelos eventos.
 */
import { ErroApi, pedir } from "@/lib/api/cliente";
import { ehFinal, lerEvento, type EventoChat } from "./eventos";
import { lerSse } from "./sse";

const HEX_32 = /^[0-9a-f]{32}$/;

export interface PedidoDeTurno {
  pergunta: string;
  /** null: primeira pergunta sem id. A API cria a conversa e devolve o id que escolheu. */
  conversaId: string | null;
  /**
   * Primeira pergunta com o `conversaId` gerado aqui (#141). A API cria a conversa com ele; se
   * ela já existe com este turno como o inicial, é o reenvio da primeira pergunta, e nada é
   * duplicado. Nas perguntas seguintes, não vai.
   */
  novaConversa?: boolean;
  /** Gerado por `novoTurnoId`. No reenvio da mesma pergunta, o MESMO valor. */
  turnoId: string;
  /** Abortar encerra o pedido e a leitura, e nenhum evento sai depois: é o botão parar. */
  signal?: AbortSignal;
}

export interface TurnoAberto {
  conversaId: string;
  turnoId: string;
  /**
   * Os eventos, na ordem. Termina depois do único evento final (`done` ou `error`); se a conexão
   * fechar antes, termina sem ele. Falha de rede, pedido abortado (`AbortError`) e evento fora do
   * contrato (`EventoInvalido`) saem como exceção de quem itera.
   */
  eventos: AsyncGenerator<EventoChat, void, undefined>;
}

function foraDoContrato(resposta: Response): ErroApi {
  // O corpo não será lido: libera a conexão.
  void resposta.body?.cancel().catch(() => undefined);
  return new ErroApi(
    resposta.status,
    "resposta_invalida",
    "A resposta do servidor veio em um formato inesperado.",
  );
}

async function* eventosDe(
  corpo: ReadableStream<Uint8Array>,
  signal: AbortSignal | undefined,
): AsyncGenerator<EventoChat, void, undefined> {
  for await (const bloco of lerSse(corpo)) {
    // O `fetch` abortado cancela a rede, mas não o que já foi lido: uma escrita só pode trazer a
    // resposta inteira. Parar é parar, então nada do que estava na fila sai depois do abort.
    signal?.throwIfAborted();
    const evento = lerEvento(bloco);
    if (evento === null) continue;
    yield evento;
    // Um turno tem um único final: o que a conexão ainda trouxer depois dele não conta.
    if (ehFinal(evento)) return;
  }
}

export async function abrirTurno({
  pergunta,
  conversaId,
  novaConversa = false,
  turnoId,
  signal,
}: PedidoDeTurno): Promise<TurnoAberto> {
  const resposta = await pedir("/v1/chat", {
    method: "POST",
    aceita: "text/event-stream",
    corpo: {
      question: pergunta,
      ...(conversaId ? { conversation_id: conversaId } : {}),
      turno_id: turnoId,
      ...(conversaId && novaConversa ? { nova_conversa: true } : {}),
    },
    signal,
  });

  // O tipo sem os parâmetros (`; charset=utf-8`), comparado inteiro.
  const tipo = (resposta.headers.get("content-type") ?? "").split(";", 1)[0]?.trim().toLowerCase();
  const conversa = resposta.headers.get("x-conversation-id") ?? "";
  if (tipo !== "text/event-stream" || resposta.body === null) throw foraDoContrato(resposta);
  // A API devolve os ids que valem para este stream. Se não forem os pedidos, os eventos são de
  // outro turno ou de outra conversa, e não podem entrar nesta.
  if (resposta.headers.get("x-turno-id") !== turnoId) throw foraDoContrato(resposta);
  if (!HEX_32.test(conversa) || (conversaId !== null && conversa !== conversaId))
    throw foraDoContrato(resposta);

  return { conversaId: conversa, turnoId, eventos: eventosDe(resposta.body, signal) };
}
