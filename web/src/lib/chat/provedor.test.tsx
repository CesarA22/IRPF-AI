import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { useState, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import type { Conversa } from "@/lib/api/tipos";
import { verificando } from "@/test/conversador";
import { handlers, servidor } from "@/test/servidor";
import {
  ProvedorDoChat,
  useChegada,
  useConversador,
  useSaidas,
  useTurno,
  useTurnoDaConversa,
} from "./provedor";

const PERGUNTA = "Quais tipos de ativo existem e quais contribuintes os usam?";
/** Um turno inteiro passa por rede simulada e cache: o segundo do padrão é pouco em máquina carregada. */
const COM_FOLGA = { timeout: 4000 };

function montar<T>(hook: () => T) {
  definirCsrf(CSRF_MOCK);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const tela = renderHook(hook, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>
        <ProvedorDoChat>{children}</ProvedorDoChat>
      </QueryClientProvider>
    ),
  });
  return { ...tela, queryClient };
}

describe("ProvedorDoChat", () => {
  it("useTurnoDaConversa acompanha o turno e volta a null quando a resposta passa para o cache", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 5 }));
    const { result, queryClient } = montar(() => ({
      conversador: useConversador(),
      turno: useTurnoDaConversa(ID_DEMO),
      deOutra: useTurnoDaConversa("f0e1d2c3b4a5f6e7d8c9b0a1f2e3d4c5"),
    }));
    expect(result.current.turno).toBeNull();

    const fases: string[] = [];
    let id: string | null = null;
    act(() => {
      id = result.current.conversador.enviar(PERGUNTA, ID_DEMO);
    });
    expect(result.current.turno).toMatchObject({ fase: "pendente", turnoId: id });
    await waitFor(() => {
      const fase = result.current.turno?.fase ?? "saiu";
      if (fases.at(-1) !== fase) fases.push(fase);
      expect(fase).toBe("saiu");
    }, COM_FOLGA);
    expect(fases.at(0)).not.toBe("saiu");
    expect(result.current.deOutra).toBeNull();
    // A conversa não estava no cache: nada é inventado, e a releitura fica para quem a abrir.
    expect(queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO))).toBeUndefined();
  });

  it("useTurno acompanha a primeira pergunta de uma conversa nova, do envio ao fim", async () => {
    // Com pausa entre os eventos, para o id da conversa ser visto antes do fim do turno.
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 10 }));
    // O id é anotado a cada renderização: esperar por ele sondando poderia olhar tarde demais.
    const conversasVistas = new Set<string>();
    const { result } = montar(() => {
      const conversador = useConversador();
      const [turnoId, definirTurnoId] = useState<string | null>(null);
      const turno = useTurno(turnoId);
      if (turno?.conversaId) conversasVistas.add(turno.conversaId);
      return { turno, enviar: () => definirTurnoId(conversador.enviar(PERGUNTA, null)) };
    });
    expect(result.current.turno).toBeNull();

    act(() => result.current.enviar());
    expect(result.current.turno).toMatchObject({ fase: "pendente", conversaId: null, pergunta: PERGUNTA });
    // O id da conversa chega com a resposta da API: é a hora de a tela ir para a página dela.
    await waitFor(() => expect(conversasVistas.size).toBe(1), COM_FOLGA);
    expect([...conversasVistas][0]).toMatch(/^[0-9a-f]{32}$/);
    await waitFor(() => expect(result.current.turno).toBeNull(), COM_FOLGA);
  });

  it("os hooks não entregam a pergunta original: com CPF, o retorno inteiro não tem o número", async () => {
    /** CPF sintético, com dígito verificador válido: o mesmo dos testes da API. */
    const CPF = "529.982.247-25";
    const temCpf = (valor: unknown) => {
      const tudo = JSON.stringify(valor);
      return tudo.includes(CPF) || tudo.includes(CPF.replace(/\D/g, ""));
    };
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { result } = montar(() => {
      const conversador = useConversador();
      const [turnoId, definirTurnoId] = useState<string | null>(null);
      return {
        conversador,
        peloId: useTurno(turnoId),
        pelaConversa: useTurnoDaConversa(ID_DEMO),
        enviar: () => definirTurnoId(conversador.enviar(`Pendências do CPF ${CPF}?`, ID_DEMO)),
      };
    });

    act(() => result.current.enviar());
    expect(result.current.peloId).toMatchObject({ fase: "pendente" });
    expect(result.current.pelaConversa).toBe(result.current.peloId);
    expect(temCpf([result.current.peloId, result.current.pelaConversa])).toBe(false);

    const id = result.current.peloId?.turnoId ?? "";
    await act(() => verificando(result.current.conversador, id));
    act(() => result.current.conversador.parar(id));
    await waitFor(() => expect(result.current.peloId).toMatchObject({ fase: "interrompida" }), COM_FOLGA);
    expect(temCpf([result.current.peloId, result.current.pelaConversa])).toBe(false);
  });

  it("ao desmontar, interrompe o que estava em andamento", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { result, unmount } = montar(() => useConversador());
    const conversador = result.current;
    let id = "";
    act(() => {
      id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    });
    await verificando(conversador, id);
    unmount();
    expect(conversador.turno(id)).toBeNull();
  });

  it("ao desmontar, para de perguntar pela conversa excluída que pode ter voltado", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const lida = vi.fn();
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", () => HttpResponse.error()),
      http.get("*/v1/conversas/:id", () => (lida(), HttpResponse.error())),
    );
    const { result, unmount } = montar(useSaidas);
    const saidas = result.current;
    await saidas.excluir({ id: ID_DEMO, titulo: "Tipos de ativo" });
    expect(await saidas.desfazer(ID_DEMO)).toBe("naoVoltou");
    saidas.fechar(ID_DEMO);
    await vi.waitFor(() => expect(lida).toHaveBeenCalledTimes(2));
    unmount();
    await vi.advanceTimersByTimeAsync(90_000);
    expect(lida).toHaveBeenCalledTimes(2);
  });

  it("o lugar escolhido no menu chega a quem está ouvindo, e só a quem ainda ouve", () => {
    const { result } = montar(useChegada);
    const [ficou, saiu] = [vi.fn(), vi.fn()];
    result.current.aoEscolher(ficou);
    const pararDeOuvir = result.current.aoEscolher(saiu);
    result.current.escolher(`/conversas/${ID_DEMO}`);
    pararDeOuvir();
    result.current.escolher("/");
    expect(ficou.mock.calls).toEqual([[`/conversas/${ID_DEMO}`], ["/"]]);
    expect(saiu.mock.calls).toEqual([[`/conversas/${ID_DEMO}`]]);
  });

  it("fora do provedor, o erro diz o que falta", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(() => renderHook(() => useConversador())).toThrow("Falta o ProvedorDoChat");
  });
});
