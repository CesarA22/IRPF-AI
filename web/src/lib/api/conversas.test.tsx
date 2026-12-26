import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { expect, it } from "vitest";
import { servidor } from "@/test/servidor";
import { chaves, useConversas, useMaisAntigas } from "./conversas";

it("a página que falhou numa lista não é falha da outra", async () => {
  servidor.use(
    http.get("*/v1/conversas", ({ request }) =>
      new URL(request.url).searchParams.has("cursor")
        ? HttpResponse.json({}, { status: 500 })
        : HttpResponse.json({ itens: [], proximo_cursor: "2" }),
    ),
  );
  const cliente = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={cliente}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(
    () => {
      const principal = useConversas();
      const arquivadas = useConversas({ arquivadas: true });
      return {
        prontas: principal.hasNextPage && arquivadas.hasNextPage,
        principal: useMaisAntigas(chaves.lista(false), principal),
        arquivadas: useMaisAntigas(chaves.lista(true), arquivadas),
      };
    },
    { wrapper },
  );
  await waitFor(() => expect(result.current.prontas).toBe(true));
  await act(() => expect(result.current.principal.pedir()).rejects.toThrow());
  expect(result.current.principal.falhou).toBe(true);
  expect(result.current.arquivadas.falhou).toBe(false);
});
