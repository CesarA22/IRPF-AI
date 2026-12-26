import { QueryCache, QueryClient } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { conversaDeExemplo, ID_DEMO, ID_ERRO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import { AGORA, servidor } from "@/test/servidor";
import { Saidas } from "./saidas";

vi.mock(import("@/lib/api/cliente"), async (original) => ({ ...(await original()), irParaLogin: vi.fn() }));

beforeEach(() => definirCsrf(CSRF_MOCK));

function novas() {
  // No app, é aqui que a consulta sem sessão leva ao login.
  const naConsulta = vi.fn();
  const queryClient = new QueryClient({ queryCache: new QueryCache({ onError: naConsulta }) });
  queryClient.setQueryData(chaves.lista(false), { pages: [], pageParams: [] });
  const aoAcabar = vi.fn();
  const pediuReleitura = () => queryClient.getQueryState(chaves.lista(false))!.isInvalidated;
  const saidas = new Saidas(queryClient, aoAcabar);
  onTestFinished(() => saidas.encerrar());
  return { queryClient, saidas, aoAcabar, pediuReleitura, naConsulta };
}
const erro = (status: number, code = "conversa_nao_encontrada") =>
  HttpResponse.json({ error: { code, message: "x" } }, { status });

type Resposta = () => Response | Promise<Response>;
/** O que a API responde ao desfazer e à leitura que confere se a conversa voltou. */
const responderAoDesfazer = (aoDesfazer: Resposta, aoLer: Resposta) =>
  servidor.use(http.post("*/v1/conversas/:id/restaurar", aoDesfazer), http.get("*/v1/conversas/:id", aoLer));
const naoAchou = () => erro(404);
const voltou = () => HttpResponse.json(conversaDeExemplo(ID_DEMO, AGORA));

/** Com o relógio falso, para o prazo da API e para a espera entre uma conferência e outra. */
function comRelogio() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  return (ms: number) => vi.advanceTimersByTimeAsync(ms);
}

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

  it("a que voltou não acaba, nem quando o prazo da exclusão passa", async () => {
    const passar = comRelogio();
    const { saidas, aoAcabar } = novas();
    await saidas.excluir(ID_DEMO);
    expect(await saidas.desfazer()).toBe("voltou");
    saidas.fechar();
    await passar(31_000);
    expect(saidas.excluidas().size).toBe(0);
    expect(aoAcabar).not.toHaveBeenCalled();
  });

  describe("sem saber se ela voltou, continua como excluída até a API responder", () => {
    /** Exclui, e o desfazer fica sem resposta. */
    async function emDuvida() {
      const passar = comRelogio();
      const nova = novas();
      await nova.saidas.excluir(ID_DEMO);
      responderAoDesfazer(HttpResponse.error, HttpResponse.error);
      expect(await nova.saidas.desfazer()).toBe("naoVoltou");
      return { ...nova, passar };
    }
    const largar: [string, (saidas: Saidas, passar: (ms: number) => Promise<unknown>) => unknown][] = [
      ["o aviso fecha", (saidas) => saidas.fechar()],
      ["outra exclusão toma o lugar do aviso", (saidas) => saidas.excluir(ID_ERRO)],
      ["o prazo passa com o aviso ainda na tela", (_, passar) => passar(31_000)],
    ];

    it.each(largar)(
      "%s: ela não volta sem resposta, e volta com a primeira que a confirma",
      async (_, sai) => {
        const { saidas, aoAcabar, passar } = await emDuvida();
        await sai(saidas, passar);
        await passar(20_000);
        expect(saidas.excluidas().has(ID_DEMO)).toBe(true);
        expect(aoAcabar).not.toHaveBeenCalledWith(ID_DEMO);
        servidor.use(http.get("*/v1/conversas/:id", voltou));
        await passar(31_000);
        expect(saidas.excluidas().has(ID_DEMO)).toBe(false);
        expect(saidas.aviso()?.conversaId).not.toBe(ID_DEMO);
        await passar(60_000);
        expect(aoAcabar).not.toHaveBeenCalledWith(ID_DEMO);
      },
    );

    it.each(largar)("%s: a API diz que ela não existe, e aí acaba, uma vez só", async (_, sai) => {
      const { saidas, aoAcabar, passar } = await emDuvida();
      servidor.use(http.get("*/v1/conversas/:id", naoAchou));
      await sai(saidas, passar);
      await passar(60_000);
      saidas.fechar();
      await passar(60_000);
      expect(saidas.excluidas().has(ID_DEMO)).toBe(true);
      expect(aoAcabar.mock.calls.filter(([id]) => id === ID_DEMO)).toHaveLength(1);
    });

    it("a sessão que vence no meio encerra a conferência, e o app fica sabendo", async () => {
      const { saidas, aoAcabar, passar, naConsulta } = await emDuvida();
      servidor.use(http.get("*/v1/conversas/:id", () => erro(401, "sessao_necessaria")));
      saidas.fechar();
      await passar(60_000);
      expect(naConsulta).toHaveBeenCalledOnce();
      expect(naConsulta.mock.calls[0]![0]).toMatchObject({ status: 401, codigo: "sessao_necessaria" });
      expect(aoAcabar).not.toHaveBeenCalled();
    });

    it("insiste com esperas cada vez maiores, até uma vez a cada 30 s", async () => {
      const { saidas, passar } = await emDuvida();
      const lidas = vi.fn();
      servidor.use(http.get("*/v1/conversas/:id", () => (lidas(), HttpResponse.error())));
      saidas.fechar();
      let vezes = 1;
      await vi.waitFor(() => expect(lidas).toHaveBeenCalledTimes(vezes));
      for (const segundos of [1, 2, 4, 8, 16, 30, 30, 30]) {
        await passar(segundos * 500);
        expect(lidas).toHaveBeenCalledTimes(vezes);
        await passar(segundos * 500);
        vezes += 1;
        await vi.waitFor(() => expect(lidas).toHaveBeenCalledTimes(vezes));
      }
    });

    it("quem tenta de novo decide, e não a leitura que já estava no ar", async () => {
      const { saidas, aoAcabar, passar } = await emDuvida();
      const leitura = Promise.withResolvers<Response>();
      const pedido = Promise.withResolvers<Response>();
      const lida = vi.fn();
      responderAoDesfazer(
        () => pedido.promise,
        () => (lida(), leitura.promise),
      );
      await passar(31_000);
      await vi.waitFor(() => expect(lida).toHaveBeenCalled());
      const desfecho = saidas.desfazer();
      leitura.resolve(naoAchou());
      await passar(100);
      expect(saidas.aviso()?.fase).toBe("desfazendo");
      expect(aoAcabar).not.toHaveBeenCalled();
      pedido.resolve(voltou());
      expect(await desfecho).toBe("voltou");
      expect(saidas.excluidas().has(ID_DEMO)).toBe(false);
      await passar(60_000);
      expect(aoAcabar).not.toHaveBeenCalled();
    });
  });

  describe("o prazo da API corre com ou sem o aviso na tela", () => {
    it("quando ele passa, a conversa acaba, uma vez só; o aviso é de quem o mostra", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(ID_DEMO);
      await passar(29_000);
      expect(aoAcabar).not.toHaveBeenCalled();
      await passar(1_500);
      expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
      expect(saidas.aviso()?.fase).toBe("feita");
      saidas.fechar();
      expect(aoAcabar).toHaveBeenCalledOnce();
    });

    it("quem ainda está no aviso depois do prazo ouve que é tarde, sem outro pedido", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(ID_DEMO);
      await passar(30_500);
      const pedido = vi.fn();
      servidor.use(http.post("*/v1/conversas/:id/restaurar", () => (pedido(), undefined)));
      expect(await saidas.desfazer()).toBe("tarde");
      expect(saidas.aviso()?.fase).toBe("tarde");
      expect(pedido).not.toHaveBeenCalled();
      expect(aoAcabar).toHaveBeenCalledOnce();
    });

    it("excluída, devolvida e excluída de novo: o prazo que vale é o da segunda vez", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(ID_DEMO);
      await saidas.desfazer();
      await passar(20_000);
      await saidas.excluir(ID_DEMO);
      await passar(29_000);
      expect(aoAcabar).not.toHaveBeenCalled();
      await passar(1_500);
      expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
    });

    it.each([
      ["volta", () => undefined, false],
      ["não volta", naoAchou, true],
    ])("ele passa com o desfazer no ar: a resposta decide, e ela %s", async (_, api, acaba) => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(ID_DEMO);
      let soltar = () => {};
      const solto = new Promise<void>((resolver) => (soltar = resolver));
      servidor.use(
        http.post("*/v1/conversas/:id/restaurar", async () => (await solto, api())),
        http.get("*/v1/conversas/:id", api),
      );
      await passar(25_000);
      const desfecho = saidas.desfazer();
      await passar(8_000);
      expect(aoAcabar).not.toHaveBeenCalled();
      soltar();
      expect(await desfecho).toBe(acaba ? "tarde" : "voltou");
      await passar(60_000);
      expect(aoAcabar).toHaveBeenCalledTimes(acaba ? 1 : 0);
      expect(saidas.excluidas().has(ID_DEMO)).toBe(acaba);
    });

    it("quem sai do app para os relógios e a conferência", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(ID_ERRO);
      const lidas = vi.fn();
      responderAoDesfazer(HttpResponse.error, () => (lidas(), HttpResponse.error()));
      await saidas.desfazer();
      await saidas.excluir(ID_DEMO);
      await vi.waitFor(() => expect(lidas).toHaveBeenCalledTimes(2));
      saidas.encerrar();
      await passar(90_000);
      expect(lidas).toHaveBeenCalledTimes(2);
      expect(aoAcabar).not.toHaveBeenCalled();
    });
  });

  it("com o desfazer no ar, não fecha nem desfaz de novo; depois do prazo, só fecha", async () => {
    const { saidas, aoAcabar } = novas();
    expect(await saidas.desfazer()).toBe("nada");
    await saidas.excluir(ID_DEMO);
    responderAoDesfazer(naoAchou, naoAchou);
    const desfecho = saidas.desfazer();
    saidas.fechar();
    expect(saidas.aviso()?.fase).toBe("desfazendo");
    expect(await saidas.desfazer()).toBe("nada");
    expect(aoAcabar).not.toHaveBeenCalled();
    expect(await desfecho).toBe("tarde");
    expect(await saidas.desfazer()).toBe("nada");
    saidas.fechar();
    expect(saidas.aviso()).toBeNull();
    expect(saidas.excluidas().has(ID_DEMO)).toBe(true);
    expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
  });

  it.each([
    ["o pedido se perdeu e a leitura diz que ela não existe", HttpResponse.error, naoAchou],
    ["a API não a achou e a leitura se perdeu", naoAchou, HttpResponse.error],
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

  const semSessao = () => erro(401, "sessao_necessaria");
  it.each([
    ["ao desfazer", semSessao, voltou],
    ["ao conferir se ela voltou", () => erro(503, "api_indisponivel"), semSessao],
  ])("a sessão que venceu %s leva ao login", async (_, aoDesfazer, aoLer) => {
    const { saidas } = novas();
    await saidas.excluir(ID_DEMO);
    responderAoDesfazer(aoDesfazer, aoLer);
    expect(await saidas.desfazer()).toBe("nada");
    expect(irParaLogin).toHaveBeenCalledOnce();
  });

  describe("o desfazer esgota os 15 s sem resposta", () => {
    async function desfazerSemResposta(aoLer: Resposta) {
      const { saidas } = novas();
      await saidas.excluir(ID_DEMO);
      const prazos: AbortController[] = [];
      const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
        expect(ms).toBe(15_000);
        return prazos[prazos.push(new AbortController()) - 1]!.signal;
      });
      onTestFinished(() => timeout.mockRestore());
      const chegou = vi.fn();
      const semResposta = () => (chegou(), new Promise<never>(() => {}));
      servidor.use(
        http.post("*/v1/conversas/:id/restaurar", semResposta, { once: true }),
        http.get("*/v1/conversas/:id", () => (chegou(), aoLer())),
      );
      const desfecho = saidas.desfazer();
      const esgotar = (vez: number) => prazos[vez]!.abort(new DOMException("Passou.", "TimeoutError"));
      await vi.waitFor(() => expect(chegou).toHaveBeenCalledTimes(1));
      esgotar(0);
      await vi.waitFor(() => expect(chegou).toHaveBeenCalledTimes(2));
      return { saidas, desfecho, esgotar };
    }

    it("mas tinha sido feito: a leitura diz que ela voltou", async () => {
      expect(await (await desfazerSemResposta(voltou)).desfecho).toBe("voltou");
    });

    it("e ela não voltou: dá para tentar de novo", async () => {
      const { saidas, desfecho } = await desfazerSemResposta(naoAchou);
      expect(await desfecho).toBe("naoVoltou");
      expect(await saidas.desfazer()).toBe("voltou");
    });

    it("e a leitura também: ela tem os 15 s dela", async () => {
      const { desfecho, esgotar } = await desfazerSemResposta(() => new Promise<never>(() => {}));
      esgotar(1);
      expect(await desfecho).toBe("naoVoltou");
    });
  });

  it.each([
    ["voltou", () => undefined, { escondida: false, acabou: false }],
    ["pode ter voltado", () => HttpResponse.error(), { escondida: true, acabou: false }],
    ["não volta mais", naoAchou, { escondida: true, acabou: true }],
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
