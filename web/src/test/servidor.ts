import { setupServer } from "msw/node";
import { criarHandlers } from "../../mocks/handlers.ts";

/** Instante de referência dos testes: 22/12/2026, 14h30 em São Paulo. */
export const AGORA = new Date("2026-12-22T17:30:00.000Z");

/**
 * Handlers novos, com a memória do mock zerada, para um teste que precise de outro modo.
 * `intervaloDoChatMs`: pausa entre os eventos do chat, para o teste agir com o turno em andamento.
 * `usuario`: de quem é a sessão, quando ela dispensa o login.
 */
export const handlers = (
  sessao: "sempre" | "cookie" = "sempre",
  opcoes: { intervaloDoChatMs?: number; usuario?: string } = {},
) => criarHandlers({ agora: () => AGORA, sessao, ...opcoes });

/** A API de mock dos testes de componente. Sem handler para a rota, o teste falha. */
export const servidor = setupServer(...handlers());
