import { setupServer } from "msw/node";
import { criarHandlers } from "../../mocks/handlers.ts";

/** Instante de referência dos testes: 22/12/2026, 14h30 em São Paulo. */
export const AGORA = new Date("2026-12-22T17:30:00.000Z");

/** Handlers novos (com o contador de login zerado) para um teste que precise de outro modo. */
export const handlers = (sessao: "sempre" | "cookie" = "sempre") =>
  criarHandlers({ agora: () => AGORA, sessao });

/** A API de mock dos testes de componente. Sem handler para a rota, o teste falha. */
export const servidor = setupServer(...handlers());
