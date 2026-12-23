import { http } from "msw";
import { servidor } from "./servidor";

/**
 * Prende o `POST /v1/chat` até o teste soltar: o turno fica em `pendente`, e dá para conferir a
 * tela com a pergunta em andamento sem depender do relógio. Devolve a função que solta.
 */
export function segurarOChat(): () => void {
  let soltar = (): void => undefined;
  const solta = new Promise<void>((resolver) => (soltar = resolver));
  servidor.use(
    http.post("*/v1/chat", async () => {
      await solta;
      return undefined; // segue para o handler do mock
    }),
  );
  return soltar;
}

/** Os `turno_id` que chegam à API pelo chat, na ordem. Vale até o fim do teste. */
export function turnosEnviados(): string[] {
  const vistos: string[] = [];
  servidor.events.on("request:start", ({ request }) => {
    if (request.method !== "POST" || !request.url.endsWith("/v1/chat")) return;
    void request
      .clone()
      .json()
      .then((corpo: { turno_id: string }) => vistos.push(corpo.turno_id));
  });
  return vistos;
}

/** O que identifica um pedido do chat: a conversa, o turno e se ele pede uma conversa nova. */
export interface PedidoDoChat {
  conversa: string | null;
  turno: string;
  nova: boolean;
}

/** Os pedidos que chegam à API pelo chat, na ordem. Vale até o fim do teste. */
export function pedidosDoChat(): PedidoDoChat[] {
  const vistos: PedidoDoChat[] = [];
  servidor.events.on("request:start", ({ request }) => {
    if (request.method !== "POST" || !request.url.endsWith("/v1/chat")) return;
    void request
      .clone()
      .json()
      .then((corpo: { conversation_id?: string; turno_id: string; nova_conversa?: boolean }) =>
        vistos.push({
          conversa: corpo.conversation_id ?? null,
          turno: corpo.turno_id,
          nova: corpo.nova_conversa === true,
        }),
      );
  });
  return vistos;
}
