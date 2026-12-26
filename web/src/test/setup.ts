import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, vi } from "vitest";
import { definirCsrf } from "@/lib/api/cliente";
import { handlers, servidor } from "./servidor";

// O jsdom não implementa estas APIs (ou não calcula layout); os componentes só precisam delas.
if (typeof window !== "undefined") {
  window.matchMedia = (consulta: string) =>
    ({
      // Tela larga por padrão: painéis fixos, sem gaveta nem folha.
      matches: consulta.includes("min-width"),
      media: consulta,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as MediaQueryList;
  Element.prototype.scrollIntoView ??= () => undefined;
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

beforeAll(() => servidor.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
  cleanup();
  // Handlers novos a cada teste: o mock guarda conversas, turnos e falhas de login.
  servidor.resetHandlers(...handlers());
  servidor.events.removeAllListeners();
  definirCsrf(null);
  vi.useRealTimers();
});
afterAll(() => servidor.close());
