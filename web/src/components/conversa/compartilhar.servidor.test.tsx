// @vitest-environment node
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Tooltip } from "radix-ui";
import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, ID_COMPARTILHADA, ID_DEMO } from "../../../mocks/dados.ts";
import { ProvedorDeAnuncios } from "@/components/shell/anuncios";
import { ContextoDoShell } from "@/components/shell/contexto";
import { ProvedorDoChat } from "@/lib/chat/provedor";
import { AGORA } from "@/test/servidor";
import { TelaConversa } from "./tela-conversa";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

/** A conversa como o servidor a monta, antes de existir navegador: sem `window`. */
function noServidor(id: string): string {
  const conversa = conversaDeExemplo(id, AGORA);
  return renderToString(
    <QueryClientProvider client={new QueryClient()}>
      <Tooltip.Provider>
        <ProvedorDoChat>
          <ContextoDoShell
            value={{
              lateralAberta: true,
              alternarLateral: vi.fn(),
              abrirMenu: vi.fn(),
              depoisDoMenu: vi.fn(),
            }}
          >
            <ProvedorDeAnuncios>
              <TelaConversa id={id} inicial={conversa} />
            </ProvedorDeAnuncios>
          </ContextoDoShell>
        </ProvedorDoChat>
      </Tooltip.Provider>
    </QueryClientProvider>,
  );
}

describe("a conversa montada no servidor", () => {
  it.each([
    ["sem link público", ID_DEMO, null],
    ["com link público ativo", ID_COMPARTILHADA, expect.any(String)],
  ])("%s: a resposta e o botão de compartilhar já vêm no HTML", (_caso, id, token) => {
    expect(typeof window).toBe("undefined");
    expect(conversaDeExemplo(id, AGORA)?.compartilhamento?.token ?? null).toEqual(token);
    const html = noServidor(id);
    expect(html).toContain('aria-label="Resposta do assistente"');
    expect(html).toContain("Compartilhar</span>");
  });
});
