/**
 * API de mock para desenvolvimento e e2e: os mesmos handlers MSW dos testes, servidos por HTTP.
 * Fica ATRÁS do proxy do Next (API_INTERNAL_URL aponta para cá), então o caminho exercitado é
 * o de produção: navegador -> /api do Next -> API.
 *
 * Uso: node mocks/servidor.ts            (porta 8787)
 *      MOCK_PORT=8788 MOCK_AGORA=2026-12-22T17:30:00Z node mocks/servidor.ts
 *      MOCK_CHAT_INTERVALO_MS=0 node mocks/servidor.ts   (chat sem pausa entre os eventos)
 */
import { criarHandlers } from "./handlers.ts";
import { servirPorHttp } from "./http.ts";

const porta = Number(process.env.MOCK_PORT ?? 8787);
const agoraFixo = process.env.MOCK_AGORA ? new Date(process.env.MOCK_AGORA) : null;
const handlers = criarHandlers({
  agora: () => agoraFixo ?? new Date(),
  intervaloDoChatMs: Number(process.env.MOCK_CHAT_INTERVALO_MS ?? 180),
});

servirPorHttp(handlers).listen(porta, "127.0.0.1", () => {
  console.log(`[mock] API de mock em http://127.0.0.1:${porta}`);
});
