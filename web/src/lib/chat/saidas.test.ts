import { QueryClient } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ID_DEMO, ID_ERRO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import { servidor } from "@/test/servidor";
import { Saidas } from "./saidas";

vi.mock(import("@/lib/api/cliente"), async (original) => ({ ...(await original()), irParaLogin: vi.fn() }));

beforeEach(() => definirCsrf(CSRF_MOCK));

function novas() {
  const queryClient = new QueryClient();
  queryClient.setQueryData(chaves.lista(false), { pages: [], pageParams: [] });
  const aoAcabar = vi.fn();
  const pediuReleitura = () => queryClient.getQueryState(chaves.lista(false))!.isInvalidated;
  return { queryClient, saidas: new Saidas(queryClient, aoAcabar), aoAcabar, pediuReleitura };
}
const erro = (status: number, code = "conversa_nao_encontrada") =>
  HttpResponse.json({ error: { code, message: "x" } }, { status });

/** O que a API responde ao desfazer e à leitura que confere se a conversa voltou. */
const responderAoDesfazer = (aoDesfazer: () => Response, aoLer: () => Response) =>
  servidor.use(http.post("*/v1/conversas/:id/restaurar", aoDesfazer), http.get("*/v1/conversas/:id", aoLer));

// O que a pessoa vê é coberto em `excluir.test.tsx`. Aqui, o que nenhuma tela consegue pedir.
describe("Saidas", () => {
  it("uma exclusão de cada vez por conversa: o desfecho é de quem pediu primeiro", async () => {
    let pedidos = 0;
    servidor.events.on("request:start", ({ request }) => void (request.method === "DELETE" && pedidos++));
    const { saidas } = novas();
    const desfechos = [saidas.excluir(ID_DEMO), saidas.excluir(ID_DEMO), saidas.excluir(ID_ERRO)];
    expect(await Promise.all(desfechos)).toEqual(["feita", "nada", "feita"]);
    expect(pedidos).toBe(2);
    expect([...saidas.excluidas()].sort()).toEqual([ID_DEMO, ID_ERRO].sort());
  });

  it("sem confirmação, relê a lista e a conversa: ela pode não existir mais", async () => {
    servidor.use(http.delete("*/v1/conversas/:id", () => erro(502, "api_indisponivel")));
    const { saidas, queryClient, pediuReleitura } = novas();
    queryClient.setQueryData(chaves.conversa(ID_DEMO), {});
    expect(await saidas.excluir(ID_DEMO)).toBe("naoSaiu");
    expect(pediuReleitura()).toBe(true);
    expect(queryClient.getQueryState(chaves.conversa(ID_DEMO))?.isInvalidated).toBe(true);
  });

  it("o prazo de desfazer é o da API, contado no relógio deste navegador", async () => {
    // O relógio do servidor está dois anos atrás. O que vale é a duração.
    servidor.use(
      http.delete("*/v1/conversas/:id", () =>
        HttpResponse.json({ excluida_em: "2024-12-22T17:30:00Z", desfazer_ate: "2024-12-22T17:30:12Z" }),
      ),
    );
    const { saidas } = novas();
    const antes = Date.now();
    await saidas.excluir(ID_DEMO);
    const { ate } = saidas.aviso()!;
    expect(ate).toBeGreaterThanOrEqual(antes + 12_000);
    expect(ate).toBeLessThanOrEqual(Date.now() + 12_000);
  });

  it("sem resposta em 15 s, não confirma, relê a lista e pode tentar de novo", async () => {
    const prazo = new AbortController();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(prazo.signal);
    const chegou = vi.fn();
    servidor.use(
      http.delete("*/v1/conversas/:id", () => (chegou(), new Promise<never>(() => {})), { once: true }),
    );
    const { saidas, pediuReleitura } = novas();
    const desfecho = saidas.excluir(ID_DEMO);
    expect(timeout).toHaveBeenCalledExactlyOnceWith(15_000);
    await vi.waitFor(() => expect(chegou).toHaveBeenCalled());
    prazo.abort(new DOMException("Passou do prazo.", "TimeoutError"));
    expect(await desfecho).toBe("naoSaiu");
    expect(saidas.excluidas().size).toBe(0);
    expect(saidas.aviso()).toBeNull();
    expect(pediuReleitura()).toBe(true);
    timeout.mockRestore();
    expect(await saidas.excluir(ID_DEMO)).toBe("feita");
  });

  it("só acaba quando o aviso sai: por fechar, ou por outra exclusão tomar o lugar dele", async () => {
    const { saidas, aoAcabar } = novas();
    await saidas.excluir(ID_DEMO);
    expect(aoAcabar).not.toHaveBeenCalled();
    await saidas.excluir(ID_ERRO);
    expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
    saidas.fechar();
    expect(aoAcabar).toHaveBeenCalledTimes(2);
    expect(aoAcabar).toHaveBeenLastCalledWith(ID_ERRO);
    saidas.fechar();
    expect(aoAcabar).toHaveBeenCalledTimes(2);
  });

  it("a que voltou, ou pode ter voltado, não acaba", async () => {
    const { saidas, aoAcabar } = novas();
    await saidas.excluir(ID_DEMO);
    expect(await saidas.desfazer()).toBe("voltou");
    saidas.fechar();
    await saidas.excluir(ID_DEMO);
    responderAoDesfazer(HttpResponse.error, HttpResponse.error);
    expect(await saidas.desfazer()).toBe("naoVoltou");
    saidas.fechar();
    expect(saidas.excluidas().size).toBe(0);
    expect(aoAcabar).not.toHaveBeenCalled();
  });

  it("com o desfazer no ar, não fecha nem desfaz de novo; depois do prazo, só fecha", async () => {
    const { saidas, aoAcabar } = novas();
    expect(await saidas.desfazer()).toBe("nada");
    await saidas.excluir(ID_DEMO);
    responderAoDesfazer(
      () => erro(404),
      () => erro(404),
    );
    const desfecho = saidas.desfazer();
    saidas.fechar();
    expect(saidas.aviso()?.fase).toBe("desfazendo");
    expect(await saidas.desfazer()).toBe("nada");
    expect(await desfecho).toBe("tarde");
    expect(await saidas.desfazer()).toBe("nada");
    saidas.fechar();
    expect(saidas.aviso()).toBeNull();
    expect(saidas.excluidas().has(ID_DEMO)).toBe(true);
    expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
  });

  it.each([
    ["o pedido se perdeu e a leitura diz que ela não existe", HttpResponse.error, () => erro(404)],
    ["a API não a achou e a leitura se perdeu", () => erro(404), HttpResponse.error],
  ])("só é tarde quando a API diz as duas coisas: %s", async (_, aoDesfazer, aoLer) => {
    const { saidas } = novas();
    await saidas.excluir(ID_DEMO);
    responderAoDesfazer(aoDesfazer, aoLer);
    expect(await saidas.desfazer()).toBe("naoVoltou");
  });

  it("a que voltou é relida, e a lista também", async () => {
    const { saidas, queryClient, pediuReleitura } = novas();
    await saidas.excluir(ID_DEMO);
    queryClient.setQueryData(chaves.conversa(ID_DEMO), {});
    expect(await saidas.desfazer()).toBe("voltou");
    expect(pediuReleitura()).toBe(true);
    expect(queryClient.getQueryState(chaves.conversa(ID_DEMO))?.isInvalidated).toBe(true);
  });

  it("desfazer com a sessão vencida leva ao login", async () => {
    const { saidas } = novas();
    await saidas.excluir(ID_DEMO);
    servidor.use(http.post("*/v1/conversas/:id/restaurar", () => erro(401, "sessao_necessaria")));
    expect(await saidas.desfazer()).toBe("nada");
    expect(irParaLogin).toHaveBeenCalledOnce();
  });

  it("desfazer sem resposta em 15 s é dúvida, e dá para tentar de novo", async () => {
    const { saidas } = novas();
    await saidas.excluir(ID_DEMO);
    const prazo = new AbortController();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(prazo.signal);
    const chegou = vi.fn();
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", () => (chegou(), new Promise<never>(() => {})), {
        once: true,
      }),
    );
    const desfecho = saidas.desfazer();
    expect(timeout).toHaveBeenCalledExactlyOnceWith(15_000);
    await vi.waitFor(() => expect(chegou).toHaveBeenCalled());
    prazo.abort(new DOMException("Passou do prazo.", "TimeoutError"));
    expect(await desfecho).toBe("naoVoltou");
    timeout.mockRestore();
    expect(await saidas.desfazer()).toBe("voltou");
  });

  it.each([
    ["voltou", () => undefined, { escondida: false, acabou: false }],
    ["pode ter voltado", () => HttpResponse.error(), { escondida: false, acabou: false }],
    ["não volta mais", () => erro(404), { escondida: true, acabou: true }],
  ])("outra exclusão no meio do desfazer: a primeira %s", async (_, api, esperado) => {
    const { saidas, aoAcabar } = novas();
    await saidas.excluir(ID_DEMO);
    let soltar = () => {};
    const solto = new Promise<void>((resolver) => (soltar = resolver));
    // Sem resposta daqui, vale a do handler padrão: a conversa volta.
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", async () => (await solto, api())),
      http.get("*/v1/conversas/:id", api),
    );
    const desfecho = saidas.desfazer();
    await saidas.excluir(ID_ERRO);
    expect(aoAcabar).not.toHaveBeenCalled();
    soltar();
    await desfecho;
    expect(saidas.excluidas().has(ID_DEMO)).toBe(esperado.escondida);
    expect(aoAcabar.mock.calls).toEqual(esperado.acabou ? [[ID_DEMO]] : []);
    expect(saidas.aviso()).toMatchObject({ conversaId: ID_ERRO, fase: "feita" });
  });

  it("quem para de assinar não é mais avisado", async () => {
    const { saidas } = novas();
    const avisos = vi.fn();
    const parar = saidas.assinar(avisos);
    await saidas.excluir(ID_DEMO);
    expect(avisos).toHaveBeenCalledOnce();
    parar();
    saidas.fechar();
    expect(avisos).toHaveBeenCalledOnce();
  });
});
