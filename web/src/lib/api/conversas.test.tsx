import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";
import { servidor } from "@/test/servidor";
import { chaves, useConversas, useMaisAntigas } from "./conversas";

it("cada lista tem as suas tentativas: nem a falha nem o pedido de uma valem para a outra", async () => {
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
  const aoFalhar = { principal: vi.fn(), arquivadas: vi.fn() };
  const { result } = renderHook(
    () => {
      const principal = useConversas();
      const arquivadas = useConversas({ arquivadas: true });
      return {
        prontas: principal.hasNextPage && arquivadas.hasNextPage,
        principal: useMaisAntigas(chaves.lista(false), principal, aoFalhar.principal),
        arquivadas: useMaisAntigas(chaves.lista(true), arquivadas, aoFalhar.arquivadas),
      };
    },
    { wrapper },
  );
  await waitFor(() => expect(result.current.prontas).toBe(true));
  act(() => result.current.principal.pedir());
  await waitFor(() => expect(result.current.principal.falhou).toBe(true));
  expect(aoFalhar.principal).toHaveBeenCalledOnce();
  expect(result.current.arquivadas.falhou).toBe(false);
  expect(aoFalhar.arquivadas).not.toHaveBeenCalled();

  act(() => {
    result.current.principal.pedir();
    result.current.arquivadas.pedir();
  });
  await waitFor(() => expect(aoFalhar.arquivadas).toHaveBeenCalledOnce());
  expect(aoFalhar.principal).toHaveBeenCalledTimes(2);
});
