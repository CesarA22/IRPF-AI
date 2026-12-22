import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, vi } from "vitest";
import { definirCsrf } from "@/lib/api/cliente";
import { servidor } from "./servidor";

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
  servidor.resetHandlers();
  definirCsrf(null);
  vi.useRealTimers();
});
afterAll(() => servidor.close());
