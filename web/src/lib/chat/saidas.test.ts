import { QueryCache, QueryClient, QueryObserver } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { conversaDeExemplo, conversasDeExemplo, ID_DEMO, ID_ERRO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { api, definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import { AGORA, servidor } from "@/test/servidor";
import { aplicarEdicao } from "./cache";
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

/** Os pedidos que mudam alguma coisa, na ordem em que saíram, com o corpo de cada um. */
function anotarMudancas(): string[] {
  const pedidos: string[] = [];
  servidor.events.on("request:start", async ({ request }) => {
    if (request.method === "GET") return;
    const corpo = request.clone().text();
    const n = pedidos.push("") - 1;
    pedidos[n] = `${request.method} ${new URL(request.url).pathname.split("/").at(-1)} ${await corpo}`.trim();
  });
  return pedidos;
}
/** Os pedidos para arquivar esta conversa só são respondidos depois de `soltar`. */
function segurarArquivo(id: string): () => void {
  let soltar = () => {};
  const solto = new Promise<void>((resolver) => (soltar = resolver));
  servidor.use(http.patch(`*/v1/conversas/${id}`, async () => void (await solto)));
  return soltar;
}

type Resposta = () => Response | Promise<Response>;
/** O que a API responde ao desfazer e à leitura que confere se a conversa voltou. */
const responderAoDesfazer = (aoDesfazer: Resposta, aoLer: Resposta) =>
  servidor.use(http.post("*/v1/conversas/:id/restaurar", aoDesfazer), http.get("*/v1/conversas/:id", aoLer));
const naoAchou = () => erro(404);
const DEMO = { id: ID_DEMO, titulo: "Tipos de ativo por contribuinte" };
const OUTRA = { id: ID_ERRO, titulo: "Cálculo do imposto devido" };
const avisoDa = (saidas: Saidas, id: string) => saidas.avisos().find(({ conversaId }) => conversaId === id);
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
    const desfechos = [saidas.excluir(DEMO), saidas.excluir(DEMO), saidas.excluir(OUTRA)];
    expect(await Promise.all(desfechos)).toEqual(["feita", "nada", "feita"]);
    expect(pedidos).toBe(2);
    expect([...saidas.excluidas()].sort()).toEqual([ID_DEMO, ID_ERRO].sort());
  });

  it("sem confirmação, relê a lista e a conversa: ela pode não existir mais", async () => {
    servidor.use(http.delete("*/v1/conversas/:id", () => erro(502, "api_indisponivel")));
    const { saidas, queryClient, pediuReleitura } = novas();
    queryClient.setQueryData(chaves.conversa(ID_DEMO), {});
    expect(await saidas.excluir(DEMO)).toBe("naoSaiu");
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
    await saidas.excluir(DEMO);
    const { ate } = avisoDa(saidas, ID_DEMO)!;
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
    const desfecho = saidas.excluir(DEMO);
    expect(timeout).toHaveBeenCalledExactlyOnceWith(15_000);
    await vi.waitFor(() => expect(chegou).toHaveBeenCalled());
    prazo.abort(new DOMException("Passou do prazo.", "TimeoutError"));
    expect(await desfecho).toBe("naoSaiu");
    expect(saidas.excluidas().size).toBe(0);
    expect(saidas.avisos()).toEqual([]);
    expect(pediuReleitura()).toBe(true);
    timeout.mockRestore();
    expect(await saidas.excluir(DEMO)).toBe("feita");
  });

  it("cada uma tem o seu aviso, a mais nova na frente, e só acaba quando o dela fecha", async () => {
    const { saidas, aoAcabar, pediuReleitura } = novas();
    await saidas.excluir(DEMO);
    await saidas.excluir(OUTRA);
    expect(saidas.avisos()).toMatchObject([
      { conversaId: ID_ERRO, titulo: OUTRA.titulo, fase: "feita" },
      { conversaId: ID_DEMO, titulo: DEMO.titulo, fase: "feita" },
    ]);
    expect(aoAcabar).not.toHaveBeenCalled();
    expect(pediuReleitura()).toBe(false);
    saidas.fechar(ID_DEMO);
    expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
    expect(pediuReleitura()).toBe(true);
    expect(saidas.avisos()).toMatchObject([{ conversaId: ID_ERRO }]);
    saidas.fechar(ID_ERRO);
    expect(aoAcabar).toHaveBeenCalledTimes(2);
    expect(aoAcabar).toHaveBeenLastCalledWith(ID_ERRO);
    expect(saidas.avisos()).toEqual([]);
  });

  it("fechar o aviso que já saiu não relê a lista de novo", async () => {
    const { saidas, queryClient, pediuReleitura } = novas();
    await saidas.excluir(DEMO);
    saidas.fechar(ID_DEMO);
    queryClient.setQueryData(chaves.lista(false), { pages: [], pageParams: [] });
    saidas.fechar(ID_DEMO);
    expect(pediuReleitura()).toBe(false);
  });

  it("a que voltou não acaba, nem quando o prazo da exclusão passa", async () => {
    const passar = comRelogio();
    const { saidas, aoAcabar } = novas();
    await saidas.excluir(DEMO);
    expect(await saidas.desfazer(ID_DEMO)).toBe("voltou");
    saidas.fechar(ID_DEMO);
    await passar(31_000);
    expect(saidas.excluidas().size).toBe(0);
    expect(aoAcabar).not.toHaveBeenCalled();
  });

  describe("sem saber se ela voltou, continua como excluída até a API responder", () => {
    /** Exclui, e o desfazer fica sem resposta. */
    async function emDuvida() {
      const passar = comRelogio();
      const nova = novas();
      await nova.saidas.excluir(DEMO);
      responderAoDesfazer(HttpResponse.error, HttpResponse.error);
      expect(await nova.saidas.desfazer(ID_DEMO)).toBe("naoVoltou");
      return { ...nova, passar };
    }
    const largar: [string, (saidas: Saidas, passar: (ms: number) => Promise<unknown>) => unknown][] = [
      ["o aviso fecha", (saidas) => saidas.fechar(ID_DEMO)],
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
        expect(saidas.avisos()).toEqual([]);
        await passar(60_000);
        expect(aoAcabar).not.toHaveBeenCalledWith(ID_DEMO);
      },
    );

    it.each(largar)("%s: a API diz que ela não existe, e aí acaba, uma vez só", async (_, sai) => {
      const { saidas, aoAcabar, passar } = await emDuvida();
      servidor.use(http.get("*/v1/conversas/:id", naoAchou));
      await sai(saidas, passar);
      await passar(60_000);
      saidas.fechar(ID_DEMO);
      await passar(60_000);
      expect(saidas.excluidas().has(ID_DEMO)).toBe(true);
      expect(aoAcabar.mock.calls.filter(([id]) => id === ID_DEMO)).toHaveLength(1);
    });

    it("a sessão que vence no meio encerra a conferência, e o app fica sabendo", async () => {
      const { saidas, aoAcabar, passar, naConsulta } = await emDuvida();
      servidor.use(http.get("*/v1/conversas/:id", () => erro(401, "sessao_necessaria")));
      saidas.fechar(ID_DEMO);
      await passar(60_000);
      expect(naConsulta).toHaveBeenCalledOnce();
      expect(naConsulta.mock.calls[0]![0]).toMatchObject({ status: 401, codigo: "sessao_necessaria" });
      expect(aoAcabar).not.toHaveBeenCalled();
    });

    it("insiste com esperas cada vez maiores, até uma vez a cada 30 s", async () => {
      const { saidas, passar } = await emDuvida();
      const lidas = vi.fn();
      servidor.use(http.get("*/v1/conversas/:id", () => (lidas(), HttpResponse.error())));
      saidas.fechar(ID_DEMO);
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
      const desfecho = saidas.desfazer(ID_DEMO);
      leitura.resolve(naoAchou());
      await passar(100);
      expect(avisoDa(saidas, ID_DEMO)?.fase).toBe("desfazendo");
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
      await saidas.excluir(DEMO);
      await passar(29_000);
      expect(aoAcabar).not.toHaveBeenCalled();
      await passar(1_500);
      expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
      expect(avisoDa(saidas, ID_DEMO)?.fase).toBe("feita");
      saidas.fechar(ID_DEMO);
      expect(aoAcabar).toHaveBeenCalledOnce();
    });

    it("quem ainda está no aviso depois do prazo ouve que é tarde, sem outro pedido", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(DEMO);
      await passar(30_500);
      const pedido = vi.fn();
      servidor.use(http.post("*/v1/conversas/:id/restaurar", () => (pedido(), undefined)));
      expect(await saidas.desfazer(ID_DEMO)).toBe("tarde");
      expect(avisoDa(saidas, ID_DEMO)?.fase).toBe("tarde");
      expect(pedido).not.toHaveBeenCalled();
      expect(aoAcabar).toHaveBeenCalledOnce();
    });

    it("excluída, devolvida e excluída de novo: o prazo que vale é o da segunda vez", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(DEMO);
      await saidas.desfazer(ID_DEMO);
      await passar(20_000);
      await saidas.excluir(DEMO);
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
      await saidas.excluir(DEMO);
      let soltar = () => {};
      const solto = new Promise<void>((resolver) => (soltar = resolver));
      servidor.use(
        http.post("*/v1/conversas/:id/restaurar", async () => (await solto, api())),
        http.get("*/v1/conversas/:id", api),
      );
      await passar(25_000);
      const desfecho = saidas.desfazer(ID_DEMO);
      await passar(8_000);
      expect(aoAcabar).not.toHaveBeenCalled();
      soltar();
      expect(await desfecho).toBe(acaba ? "tarde" : "voltou");
      await passar(60_000);
      expect(aoAcabar).toHaveBeenCalledTimes(acaba ? 1 : 0);
      expect(saidas.excluidas().has(ID_DEMO)).toBe(acaba);
    });

    it("ele passa com o desfazer no ar, que fica sem resposta: a API é perguntada até dizer", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(DEMO);
      const solto = Promise.withResolvers<Response>();
      responderAoDesfazer(() => solto.promise, HttpResponse.error);
      await passar(25_000);
      const desfecho = saidas.desfazer(ID_DEMO);
      await passar(8_000);
      solto.resolve(HttpResponse.error());
      expect(await desfecho).toBe("naoVoltou");
      servidor.use(http.get("*/v1/conversas/:id", naoAchou));
      await passar(31_000);
      expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
      expect(avisoDa(saidas, ID_DEMO)?.fase).toBe("tarde");
    });

    it("quem sai do app para os relógios e a conferência", async () => {
      const passar = comRelogio();
      const { saidas, aoAcabar } = novas();
      await saidas.excluir(OUTRA);
      const lidas = vi.fn();
      responderAoDesfazer(HttpResponse.error, () => (lidas(), HttpResponse.error()));
      await saidas.desfazer(ID_ERRO);
      saidas.fechar(ID_ERRO);
      await saidas.excluir(DEMO);
      await vi.waitFor(() => expect(lidas).toHaveBeenCalledTimes(2));
      saidas.encerrar();
      await passar(90_000);
      expect(lidas).toHaveBeenCalledTimes(2);
      expect(aoAcabar).not.toHaveBeenCalled();
    });
  });

  it("com o desfazer no ar, não fecha nem desfaz de novo; depois do prazo, só fecha", async () => {
    const { saidas, aoAcabar } = novas();
    expect(await saidas.desfazer(ID_DEMO)).toBe("nada");
    await saidas.excluir(DEMO);
    responderAoDesfazer(naoAchou, naoAchou);
    const desfecho = saidas.desfazer(ID_DEMO);
    saidas.fechar(ID_DEMO);
    expect(avisoDa(saidas, ID_DEMO)?.fase).toBe("desfazendo");
    expect(await saidas.desfazer(ID_DEMO)).toBe("nada");
    expect(aoAcabar).not.toHaveBeenCalled();
    expect(await desfecho).toBe("tarde");
    expect(await saidas.desfazer(ID_DEMO)).toBe("tarde");
    saidas.fechar(ID_DEMO);
    expect(saidas.avisos()).toEqual([]);
    expect(saidas.excluidas().has(ID_DEMO)).toBe(true);
    expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
  });

  it.each([
    ["o pedido se perdeu e a leitura diz que ela não existe", HttpResponse.error, naoAchou],
    ["a API não a achou e a leitura se perdeu", naoAchou, HttpResponse.error],
  ])("só é tarde quando a API diz as duas coisas: %s", async (_, aoDesfazer, aoLer) => {
    const { saidas } = novas();
    await saidas.excluir(DEMO);
    responderAoDesfazer(aoDesfazer, aoLer);
    expect(await saidas.desfazer(ID_DEMO)).toBe("naoVoltou");
  });

  it("a que voltou é relida, e a lista também", async () => {
    const { saidas, queryClient, pediuReleitura } = novas();
    await saidas.excluir(DEMO);
    queryClient.setQueryData(chaves.conversa(ID_DEMO), {});
    expect(await saidas.desfazer(ID_DEMO)).toBe("voltou");
    expect(pediuReleitura()).toBe(true);
    expect(queryClient.getQueryState(chaves.conversa(ID_DEMO))?.isInvalidated).toBe(true);
  });

  const semSessao = () => erro(401, "sessao_necessaria");
  it.each([
    ["ao desfazer", semSessao, voltou],
    ["ao conferir se ela voltou", () => erro(503, "api_indisponivel"), semSessao],
  ])("a sessão que venceu %s leva ao login", async (_, aoDesfazer, aoLer) => {
    const { saidas } = novas();
    await saidas.excluir(DEMO);
    responderAoDesfazer(aoDesfazer, aoLer);
    expect(await saidas.desfazer(ID_DEMO)).toBe("nada");
    expect(irParaLogin).toHaveBeenCalledOnce();
  });

  describe("o desfazer esgota os 15 s sem resposta", () => {
    async function desfazerSemResposta(aoLer: Resposta) {
      const { saidas } = novas();
      await saidas.excluir(DEMO);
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
      const desfecho = saidas.desfazer(ID_DEMO);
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
      expect(await saidas.desfazer(ID_DEMO)).toBe("voltou");
    });

    it("e a leitura também: ela tem os 15 s dela", async () => {
      const { desfecho, esgotar } = await desfazerSemResposta(() => new Promise<never>(() => {}));
      esgotar(1);
      expect(await desfecho).toBe("naoVoltou");
    });
  });

  it.each([
    ["voltou", () => undefined, { fase: undefined, acabou: false }],
    ["pode ter voltado", () => HttpResponse.error(), { fase: "naoVoltou", acabou: false }],
    ["não volta mais", naoAchou, { fase: "tarde", acabou: true }],
  ])("outra exclusão no meio do desfazer: a primeira %s, e o aviso da outra não muda", async (...caso) => {
    const [, api, esperado] = caso;
    const { saidas, aoAcabar } = novas();
    await saidas.excluir(DEMO);
    let soltar = () => {};
    const solto = new Promise<void>((resolver) => (soltar = resolver));
    // Sem resposta daqui, vale a do handler padrão: a conversa volta.
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", async () => (await solto, api())),
      http.get("*/v1/conversas/:id", api),
    );
    const desfecho = saidas.desfazer(ID_DEMO);
    await saidas.excluir(OUTRA);
    const daOutra = avisoDa(saidas, ID_ERRO);
    expect(aoAcabar).not.toHaveBeenCalled();
    soltar();
    await desfecho;
    expect(avisoDa(saidas, ID_DEMO)?.fase).toBe(esperado.fase);
    expect(saidas.excluidas().has(ID_DEMO)).toBe(esperado.fase !== undefined);
    expect(aoAcabar.mock.calls).toEqual(esperado.acabou ? [[ID_DEMO]] : []);
    expect(avisoDa(saidas, ID_ERRO)).toBe(daOutra);
  });

  it("quem para de assinar não é mais avisado", async () => {
    const { saidas } = novas();
    const avisos = vi.fn();
    const parar = saidas.assinar(avisos);
    await saidas.excluir(DEMO);
    expect(avisos).toHaveBeenCalledTimes(2);
    parar();
    saidas.fechar(ID_DEMO);
    expect(avisos).toHaveBeenCalledTimes(2);
  });

  describe("um pedido de cada vez por conversa", () => {
    it("dois diferentes saem um depois do outro, e vale o último; o da outra conversa não espera", async () => {
      const pedidos = anotarMudancas();
      const soltar = segurarArquivo(ID_DEMO);
      const { saidas } = novas();
      const desfechos = [saidas.arquivar(DEMO, "arquivar"), saidas.arquivar(DEMO, "desarquivar")];
      expect(await saidas.excluir(OUTRA)).toBe("feita");
      await vi.waitFor(() =>
        expect(pedidos.toSorted()).toEqual([`DELETE ${ID_ERRO}`, `PATCH ${ID_DEMO} {"arquivada":true}`]),
      );
      expect([saidas.ocupada(ID_DEMO), saidas.ocupada(ID_ERRO)]).toEqual([true, false]);
      soltar();
      expect(await desfechos[0]).toBe("feita");
      // O primeiro acabou, e o segundo está no ar: repeti-lo não é outra tentativa.
      expect(saidas.ocupada(ID_DEMO)).toBe(true);
      expect(await saidas.arquivar(DEMO, "desarquivar")).toBe("nada");
      expect(await desfechos[1]).toBe("feita");
      expect(pedidos).toHaveLength(3);
      expect(pedidos.at(-1)).toBe(`PATCH ${ID_DEMO} {"arquivada":false}`);
      expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ saida: "desarquivar", fase: "feita" });
      expect(saidas.ocupada(ID_DEMO)).toBe(false);
    });

    it("quem assina vê a conversa ocupada no começo e livre no fim, com ou sem confirmação", async () => {
      const { saidas } = novas();
      const vistas: boolean[] = [];
      saidas.assinar(() => vistas.push(saidas.ocupada(ID_DEMO)));
      await saidas.arquivar(DEMO, "arquivar");
      expect(vistas).toEqual([true, false]);
      vistas.length = 0;
      servidor.use(http.patch("*/v1/conversas/:id", HttpResponse.error));
      await saidas.desfazer(ID_DEMO);
      expect(vistas).toEqual([true, false]);
    });

    it("o desfazer que esperava a vez não vale para a saída que veio depois dele", async () => {
      const pedidos = anotarMudancas();
      const { saidas } = novas();
      await saidas.arquivar(DEMO, "arquivar");
      const soltar = segurarArquivo(ID_DEMO);
      const saida = saidas.arquivar(DEMO, "desarquivar");
      const volta = saidas.desfazer(ID_DEMO);
      soltar();
      expect(await saida).toBe("feita");
      expect(await volta).toBe("nada");
      expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ saida: "desarquivar", fase: "feita" });
      expect(pedidos).toEqual([true, false].map((a) => `PATCH ${ID_DEMO} {"arquivada":${a}}`));
    });

    it("o desfazer que espera a vez vale, mesmo que a pessoa o peça de novo", async () => {
      const pedidos = anotarMudancas();
      const { saidas } = novas();
      await saidas.arquivar(DEMO, "arquivar");
      const exclusao = Promise.withResolvers<Response>();
      servidor.use(http.delete("*/v1/conversas/:id", () => exclusao.promise));
      const saida = saidas.excluir(DEMO);
      const volta = saidas.desfazer(ID_DEMO);
      expect(await saidas.desfazer(ID_DEMO)).toBe("nada");
      exclusao.resolve(erro(502, "api_indisponivel"));
      expect(await saida).toBe("naoSaiu");
      expect(await volta).toBe("voltou");
      expect(saidas.avisos()).toEqual([]);
      expect(pedidos.at(-1)).toBe(`PATCH ${ID_DEMO} {"arquivada":false}`);
    });

    it("com um pedido dela no ar, o aviso não fecha: a resposta ainda vai dizer algo", async () => {
      const { saidas } = novas();
      await saidas.arquivar(DEMO, "arquivar");
      const soltar = segurarArquivo(ID_DEMO);
      const saida = saidas.arquivar(DEMO, "desarquivar");
      saidas.fechar(ID_DEMO);
      expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ saida: "arquivar", fase: "feita" });
      soltar();
      await saida;
      saidas.fechar(ID_DEMO);
      expect(saidas.avisos()).toEqual([]);
    });
  });

  describe("o nome que a API confirma com um pedido no ar", () => {
    const NOVO = { titulo: "Nome novo", titulo_origem: "manual" } as const;
    const COMO_ERA = conversasDeExemplo(AGORA).find(({ id }) => id === ID_DEMO)!;
    const pagina = (...itens: object[]) => ({ pages: [{ itens, proximo_cursor: null }], pageParams: [null] });
    const renomeada = { ...COMO_ERA, ...NOVO };

    /** A API respondeu com o nome de antes, e a resposta só chega depois de `soltar`. */
    function responderDepois(metodo: "patch" | "delete", resposta: () => Response) {
      const solto = Promise.withResolvers<void>();
      servidor.use(http[metodo]("*/v1/conversas/:id", () => solto.promise.then(resposta)));
      return solto.resolve;
    }
    const arquivadaComOutroNome = () => HttpResponse.json({ ...COMO_ERA, arquivada: true });

    it("vale no aviso e na lista para onde ela vai, mesmo que ela já não esteja em nenhuma", async () => {
      const soltar = responderDepois("patch", arquivadaComOutroNome);
      const { saidas, queryClient } = novas();
      queryClient.setQueryData(chaves.lista(true), pagina());
      const desfecho = saidas.arquivar(DEMO, "arquivar");
      saidas.renomear(renomeada);
      soltar();
      expect(await desfecho).toBe("feita");
      expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe(NOVO.titulo);
      expect(queryClient.getQueryData(chaves.lista(true))).toMatchObject(
        pagina({ ...renomeada, arquivada: true }),
      );
    });

    it("com a volta no ar, é com ele que ela volta", async () => {
      const { saidas, queryClient } = novas();
      await saidas.arquivar(DEMO, "arquivar");
      const soltar = responderDepois("patch", () => HttpResponse.json(COMO_ERA));
      queryClient.setQueryData(chaves.lista(false), pagina());
      const desfecho = saidas.desfazer(ID_DEMO);
      saidas.renomear(renomeada);
      expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ titulo: NOVO.titulo, fase: "desfazendo" });
      soltar();
      expect(await desfecho).toBe("voltou");
      expect(queryClient.getQueryData(chaves.lista(false))).toMatchObject(pagina(renomeada));
    });

    it.each([
      ["a exclusão confirmada", "delete", () => erro(404), "excluir", "feita"],
      ["o arquivamento sem confirmação", "patch", () => erro(502), "arquivar", "naoSaiu"],
    ] as const)("vale no aviso: %s", async (_, metodo, resposta, saida, fase) => {
      const soltar = responderDepois(metodo, resposta);
      const { saidas } = novas();
      const desfecho = saida === "excluir" ? saidas.excluir(DEMO) : saidas.arquivar(DEMO, saida);
      saidas.renomear(renomeada);
      soltar();
      expect(await desfecho).toBe(fase);
      expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ titulo: NOVO.titulo, saida, fase });
    });

    it("não se perde quando outro pedido entra na fila", async () => {
      const soltar = responderDepois("patch", arquivadaComOutroNome);
      const { saidas, queryClient } = novas();
      queryClient.setQueryData(chaves.lista(true), pagina());
      const arquivamento = saidas.arquivar(DEMO, "arquivar");
      saidas.renomear(renomeada);
      const exclusao = saidas.excluir({ ...DEMO, titulo: NOVO.titulo });
      soltar();
      expect(await arquivamento).toBe("feita");
      expect(queryClient.getQueryData(chaves.lista(true))).toMatchObject(
        pagina({ ...renomeada, arquivada: true }),
      );
      await exclusao;
    });

    it("o título que chegou às listas de outro jeito também vale no aviso", async () => {
      const soltar = responderDepois("patch", arquivadaComOutroNome);
      const { saidas, queryClient } = novas();
      const desfecho = saidas.arquivar(DEMO, "arquivar");
      queryClient.setQueryData(chaves.lista(false), pagina({ ...COMO_ERA, titulo: "Título do modelo" }));
      soltar();
      await desfecho;
      expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe("Título do modelo");
    });

    it("um nome de antes do pedido não vale sobre o que a pessoa viu ao pedir", async () => {
      const { saidas } = novas();
      saidas.renomear({ ...renomeada, titulo: "Nome antigo" });
      await saidas.arquivar(DEMO, "arquivar");
      expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe(DEMO.titulo);
    });

    it("com ela já fora da lista, o aviso passa a dizê-lo, e o desfazer que espera a vez continua valendo", async () => {
      const { saidas } = novas();
      await saidas.arquivar(DEMO, "arquivar");
      await saidas.arquivar(OUTRA, "arquivar");
      const daOutra = avisoDa(saidas, ID_ERRO);
      const soltar = responderDepois("delete", () => erro(502));
      const exclusao = saidas.excluir(DEMO);
      const volta = saidas.desfazer(ID_DEMO);
      const mudou = vi.fn();
      saidas.assinar(mudou);
      saidas.renomear(renomeada);
      expect(mudou).toHaveBeenCalledOnce();
      expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ titulo: NOVO.titulo, saida: "arquivar" });
      expect(avisoDa(saidas, ID_ERRO)).toBe(daOutra);
      soltar();
      expect(await exclusao).toBe("naoSaiu");
      expect(await volta).toBe("voltou");
    });
  });

  describe("o nome que a página da conversa tinha antes de outra aba mudá-lo, e a lista já tem o novo", () => {
    const NOVO = "Título confirmado em outra aba";
    const COMO_ERA = conversasDeExemplo(AGORA).find(({ id }) => id === ID_DEMO)!;
    const NA_LISTA = { ...COMO_ERA, titulo: NOVO, titulo_origem: "manual" as const };
    const CLICADA = { id: ID_DEMO, titulo: NOVO };
    const pagina = (...itens: object[]) => ({ pages: [{ itens, proximo_cursor: null }], pageParams: [null] });
    const nomeDito = (saidas: Saidas) => saidas.nomeDe({ id: ID_DEMO, titulo: "o de quem pergunta" });

    /** `aberta`: a página está na tela. Senão, a pessoa a visitou e saiu, e ela continua no cache. */
    async function comAPaginaDeAntes(aberta: boolean) {
      const { saidas, queryClient } = novas();
      await api(`/v1/conversas/${ID_DEMO}`, { method: "PATCH", corpo: { titulo: NOVO } });
      queryClient.setQueryData(chaves.lista(false), pagina(NA_LISTA));
      queryClient.setQueryData(chaves.conversa(ID_DEMO), conversaDeExemplo(ID_DEMO, AGORA));
      if (aberta) {
        const naTela = new QueryObserver(queryClient, {
          queryKey: chaves.conversa(ID_DEMO),
          queryFn: () => new Promise<never>(() => {}),
          staleTime: Infinity,
        });
        onTestFinished(naTela.subscribe(() => {}));
      }
      return { saidas, queryClient };
    }

    it.each([
      ["que a pessoa deixou", false],
      ["aberta", true],
    ])("página %s: não vale no aviso, e a conversa volta com o que a API confirma", async (_, aberta) => {
      const { saidas, queryClient } = await comAPaginaDeAntes(aberta);
      expect(await saidas.arquivar(CLICADA, "arquivar")).toBe("feita");
      expect(queryClient.getQueryData(chaves.lista(false))).toMatchObject(pagina());
      expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe(NOVO);
      expect(nomeDito(saidas)).toBe(NOVO);
      // A página, vista ou não, passa a dizer que ela está arquivada.
      expect(queryClient.getQueryData(chaves.conversa(ID_DEMO))).toMatchObject({
        titulo: DEMO.titulo,
        arquivada: true,
      });

      expect(await saidas.desfazer(ID_DEMO)).toBe("voltou");
      expect(queryClient.getQueryData(chaves.lista(false))).toMatchObject(pagina(NA_LISTA));
      expect(queryClient.getQueryData(chaves.conversa(ID_DEMO))).toMatchObject({ arquivada: false });
    });

    it("excluída, e a linha já saiu com a releitura: o aviso segue com o nome que a linha tinha", async () => {
      const { saidas, queryClient } = await comAPaginaDeAntes(false);
      expect(await saidas.excluir(CLICADA)).toBe("feita");
      queryClient.setQueryData(chaves.lista(false), pagina());
      expect(nomeDito(saidas)).toBe(NOVO);
    });

    it("sem aviso e sem linha, o nome é o de quem pergunta, e não o da página que ninguém vê", async () => {
      const { saidas, queryClient } = await comAPaginaDeAntes(false);
      queryClient.setQueryData(chaves.lista(false), pagina());
      expect(nomeDito(saidas)).toBe("o de quem pergunta");
    });

    describe("e a linha sai da lista com o pedido no ar, antes de a confirmação chegar", () => {
      type Pedido = { saida?: "arquivar" | "desarquivar"; responder?: () => Response };
      const lidas = (queryClient: QueryClient, arquivadas: boolean) =>
        queryClient.getQueryData(chaves.lista(arquivadas));

      /**
       * A API já fez a mudança, e a releitura que outra saída pediu não traz mais a conversa. A outra lista
       * está carregada, e a releitura dela ainda não chegou. `responder`: o que a API diz, se não confirma.
       */
      async function semALinha(aberta: boolean, { saida = "arquivar", responder }: Pedido = {}) {
        const { saidas, queryClient } = await comAPaginaDeAntes(aberta);
        const arquivada = saida === "desarquivar";
        queryClient.setQueryData(chaves.lista(arquivada), pagina({ ...NA_LISTA, arquivada }));
        queryClient.setQueryData(chaves.lista(!arquivada), pagina());
        const solta = Promise.withResolvers<void>();
        servidor.use(
          http.patch(`*/v1/conversas/${ID_DEMO}`, async () => (await solta.promise, responder?.())),
        );
        const desfecho = saidas.arquivar(CLICADA, saida);
        queryClient.setQueryData(chaves.lista(arquivada), pagina());
        return { saidas, queryClient, desfecho, soltar: solta.resolve };
      }

      it.each([
        ["aberta, ao arquivar", true, "arquivar" as const],
        ["aberta, ao desarquivar", true, "desarquivar" as const],
        ["que a pessoa deixou (controle)", false, "arquivar" as const],
      ])(
        "página %s: o aviso e a linha que entra na outra lista levam o nome que a linha tinha",
        async (_, aberta, saida) => {
          const { saidas, queryClient, desfecho, soltar } = await semALinha(aberta, { saida });
          const arquivada = saida === "arquivar";
          soltar();
          expect(await desfecho).toBe("feita");
          expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe(NOVO);
          expect(lidas(queryClient, arquivada)).toMatchObject(
            pagina({ id: ID_DEMO, titulo: NOVO, arquivada }),
          );
          expect(nomeDito(saidas)).toBe(NOVO);
          // A página fica com o que tinha até ser relida, e só ganha a marca.
          expect(queryClient.getQueryData(chaves.conversa(ID_DEMO))).toMatchObject({
            titulo: DEMO.titulo,
            arquivada,
          });
        },
      );

      it("sem confirmação, o aviso também leva o nome que a linha tinha", async () => {
        const responder = () => erro(502, "api_indisponivel");
        const { saidas, desfecho, soltar } = await semALinha(true, { responder });
        soltar();
        expect(await desfecho).toBe("naoSaiu");
        expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ fase: "naoSaiu", titulo: NOVO });
        expect(nomeDito(saidas)).toBe(NOVO);
      });

      it.each([
        ["outro", "Nome da pessoa"],
        ["o mesmo que a página já tinha", DEMO.titulo],
      ])("o nome que a API confirma com o pedido no ar continua valendo: %s", async (_, titulo) => {
        const { saidas, queryClient, desfecho, soltar } = await semALinha(true);
        const editada = { ...NA_LISTA, titulo };
        aplicarEdicao(queryClient, editada);
        saidas.renomear(editada);
        soltar();
        expect(await desfecho).toBe("feita");
        expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe(titulo);
        expect(lidas(queryClient, true)).toMatchObject(pagina({ id: ID_DEMO, titulo, arquivada: true }));
      });

      it("a página que muda de nome com o pedido no ar diz o novo", async () => {
        const { saidas, queryClient, desfecho, soltar } = await semALinha(true);
        const relida = { ...conversaDeExemplo(ID_DEMO, AGORA)!, titulo: "Nome que a releitura trouxe" };
        queryClient.setQueryData(chaves.conversa(ID_DEMO), relida);
        soltar();
        expect(await desfecho).toBe("feita");
        expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe(relida.titulo);
        expect(lidas(queryClient, true)).toMatchObject(pagina({ id: ID_DEMO, titulo: relida.titulo }));
      });
    });

    describe("e a página aberta é relida depois de a conversa sair, com um nome mais novo que o do aviso", () => {
      const MAIS_NOVO = "Nome que outra aba deu depois";
      const falha = () => erro(502, "api_indisponivel");

      /** `saiu`: a API arquivou. Senão, a resposta se perdeu, e o aviso é o do que não foi confirmado. */
      async function comAPaginaRelida(saiu: boolean) {
        const { saidas, queryClient } = await comAPaginaDeAntes(true);
        if (!saiu) servidor.use(http.patch(`*/v1/conversas/${ID_DEMO}`, falha, { once: true }));
        expect(await saidas.arquivar(CLICADA, "arquivar")).toBe(saiu ? "feita" : "naoSaiu");
        // A lista relida já não a traz, e as arquivadas não foram abertas: quem diz o nome é a página.
        queryClient.setQueryData(chaves.lista(false), pagina());
        const relida = { ...conversaDeExemplo(ID_DEMO, AGORA)!, titulo: MAIS_NOVO, arquivada: saiu };
        await api(`/v1/conversas/${ID_DEMO}`, { method: "PATCH", corpo: { titulo: MAIS_NOVO } });
        queryClient.setQueryData(chaves.conversa(ID_DEMO), relida);
        expect(avisoDa(saidas, ID_DEMO)?.titulo).toBe(NOVO);
        expect(nomeDito(saidas)).toBe(MAIS_NOVO);
        return { saidas, queryClient };
      }

      it.each([
        ["confirmada", undefined, "voltou"],
        ["sem confirmação", falha, "naoVoltou"],
      ])(
        "desfazer não troca esse nome pelo que o aviso guardava: volta %s",
        async (_, responder, desfecho) => {
          const { saidas } = await comAPaginaRelida(true);
          const solta = Promise.withResolvers<void>();
          servidor.use(
            http.patch(`*/v1/conversas/${ID_DEMO}`, async () => (await solta.promise, responder?.())),
          );
          const volta = saidas.desfazer(ID_DEMO);
          expect(nomeDito(saidas)).toBe(MAIS_NOVO);
          solta.resolve();
          expect(await volta).toBe(desfecho);
          expect(nomeDito(saidas)).toBe(MAIS_NOVO);
        },
      );

      it("tentar de novo pelo aviso, que guarda o nome antigo, leva o que a tela dizia", async () => {
        const { saidas } = await comAPaginaRelida(false);
        const soltar = segurarArquivo(ID_DEMO);
        const ida = saidas.arquivar({ id: ID_DEMO, titulo: NOVO }, "arquivar");
        expect(nomeDito(saidas)).toBe(MAIS_NOVO);
        soltar();
        expect(await ida).toBe("feita");
        expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ fase: "feita", titulo: MAIS_NOVO });
        expect(nomeDito(saidas)).toBe(MAIS_NOVO);
      });
    });
  });

  it("a conversa que sai de novo troca o aviso dela onde está, e o das outras não muda", async () => {
    const { saidas, aoAcabar } = novas();
    await saidas.arquivar(DEMO, "arquivar");
    await saidas.arquivar(OUTRA, "arquivar");
    const daOutra = avisoDa(saidas, ID_ERRO);
    await saidas.excluir({ ...DEMO, titulo: "Outro nome" });
    expect(saidas.avisos()).toMatchObject([
      { conversaId: ID_ERRO, saida: "arquivar" },
      { conversaId: ID_DEMO, saida: "excluir", titulo: "Outro nome", fase: "feita" },
    ]);
    expect(avisoDa(saidas, ID_ERRO)).toBe(daOutra);
    // Só a excluída acaba quando o aviso fecha.
    saidas.fechar(ID_ERRO);
    expect(aoAcabar).not.toHaveBeenCalled();
    saidas.fechar(ID_DEMO);
    expect(aoAcabar).toHaveBeenCalledExactlyOnceWith(ID_DEMO);
  });

  it.each([
    ["arquivar", true],
    ["desarquivar", false],
  ] as const)(
    "desfazer %s é o pedido contrário, e o que não foi confirmado se repete",
    async (saida, para) => {
      const pedidos = anotarMudancas();
      const { saidas, aoAcabar, queryClient, pediuReleitura } = novas();
      queryClient.setQueryData(chaves.conversa(ID_DEMO), conversaDeExemplo(ID_DEMO, AGORA));
      const antes = Date.now();
      expect(await saidas.arquivar(DEMO, saida)).toBe("feita");
      expect(saidas.avisos()).toMatchObject([
        { conversaId: ID_DEMO, titulo: DEMO.titulo, saida, fase: "feita" },
      ]);
      const { ate } = avisoDa(saidas, ID_DEMO)!;
      expect(ate).toBeGreaterThanOrEqual(antes + 30_000);
      expect(ate).toBeLessThanOrEqual(Date.now() + 30_000);
      expect(pediuReleitura()).toBe(true);
      expect(queryClient.getQueryState(chaves.conversa(ID_DEMO))?.isInvalidated).toBe(true);

      servidor.use(http.patch("*/v1/conversas/:id", () => erro(502, "api_indisponivel"), { once: true }));
      queryClient.setQueryData(chaves.lista(false), { pages: [], pageParams: [] });
      expect(await saidas.desfazer(ID_DEMO)).toBe("naoVoltou");
      expect(avisoDa(saidas, ID_DEMO)?.fase).toBe("naoVoltou");
      expect(pediuReleitura()).toBe(true);
      expect(await saidas.desfazer(ID_DEMO)).toBe("voltou");
      expect(saidas.avisos()).toEqual([]);
      const [ida, volta] = [para, !para].map((arquivada) => `PATCH ${ID_DEMO} {"arquivada":${arquivada}}`);
      expect(pedidos).toEqual([ida, volta, volta]);
      expect(aoAcabar).not.toHaveBeenCalled();
    },
  );

  it.each([
    ["a API não responde bem", () => erro(502, "api_indisponivel")],
    ["ela não existe mais", () => erro(404)],
  ])("arquivar sem confirmação diz que não sabe, e a releitura mostra: %s", async (_, api) => {
    servidor.use(http.patch("*/v1/conversas/:id", api));
    const { saidas, queryClient, pediuReleitura } = novas();
    queryClient.setQueryData(chaves.conversa(ID_DEMO), {});
    expect(await saidas.arquivar(DEMO, "arquivar")).toBe("naoSaiu");
    expect(avisoDa(saidas, ID_DEMO)).toMatchObject({ saida: "arquivar", fase: "naoSaiu" });
    expect(pediuReleitura()).toBe(true);
    expect(queryClient.getQueryState(chaves.conversa(ID_DEMO))?.isInvalidated).toBe(true);
    // Não há o que desfazer do que não se sabe se foi feito.
    expect(await saidas.desfazer(ID_DEMO)).toBe("nada");
  });

  it("arquivar tem 15 s para ser confirmado", async () => {
    const prazo = new AbortController();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(prazo.signal);
    onTestFinished(() => timeout.mockRestore());
    const chegou = vi.fn();
    servidor.use(http.patch("*/v1/conversas/:id", () => (chegou(), new Promise<never>(() => {}))));
    const { saidas } = novas();
    const desfecho = saidas.arquivar(DEMO, "arquivar");
    expect(timeout).toHaveBeenCalledExactlyOnceWith(15_000);
    await vi.waitFor(() => expect(chegou).toHaveBeenCalled());
    prazo.abort(new DOMException("Passou do prazo.", "TimeoutError"));
    expect(await desfecho).toBe("naoSaiu");
  });

  it("desfazer o arquivamento da que não existe mais é tarde, e fechar o aviso só fecha", async () => {
    const pedidos = anotarMudancas();
    const { saidas, aoAcabar, queryClient, pediuReleitura } = novas();
    await saidas.arquivar(DEMO, "arquivar");
    servidor.use(http.patch("*/v1/conversas/:id", () => erro(404)));
    expect(await saidas.desfazer(ID_DEMO)).toBe("tarde");
    expect(avisoDa(saidas, ID_DEMO)?.fase).toBe("tarde");
    expect(await saidas.desfazer(ID_DEMO)).toBe("tarde");
    expect(pedidos).toHaveLength(2);
    queryClient.setQueryData(chaves.lista(false), { pages: [], pageParams: [] });
    saidas.fechar(ID_DEMO);
    expect(saidas.avisos()).toEqual([]);
    expect(pediuReleitura()).toBe(false);
    expect(aoAcabar).not.toHaveBeenCalled();
  });

  it.each(["arquivar", "desfazer o arquivamento"])(
    "com a sessão vencida, %s leva ao login sem dizer que falhou",
    async (pedido) => {
      const { saidas } = novas();
      if (pedido !== "arquivar") await saidas.arquivar(DEMO, "arquivar");
      servidor.use(http.patch("*/v1/conversas/:id", semSessao));
      const desfecho = pedido === "arquivar" ? saidas.arquivar(DEMO, "arquivar") : saidas.desfazer(ID_DEMO);
      expect(await desfecho).toBe("nada");
      expect(irParaLogin).toHaveBeenCalledOnce();
      expect(avisoDa(saidas, ID_DEMO)?.fase).toBe(pedido === "arquivar" ? undefined : "desfazendo");
    },
  );

  it("outra conversa arquivada no meio do desfazer: cada aviso segue o seu", async () => {
    const { saidas } = novas();
    await saidas.arquivar(DEMO, "arquivar");
    const soltar = segurarArquivo(ID_DEMO);
    const desfecho = saidas.desfazer(ID_DEMO);
    expect(await saidas.arquivar(OUTRA, "arquivar")).toBe("feita");
    const daOutra = avisoDa(saidas, ID_ERRO);
    soltar();
    expect(await desfecho).toBe("voltou");
    expect(saidas.avisos()).toEqual([daOutra]);
  });
});
