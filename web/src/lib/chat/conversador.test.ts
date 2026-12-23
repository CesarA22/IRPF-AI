import { InfiniteQueryObserver, QueryClient, type InfiniteData } from "@tanstack/react-query";
import { getResponse, http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { tituloProvisorio } from "../../../mocks/chat.ts";
import { ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { api, definirCsrf } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import type { Conversa, PaginaConversas } from "@/lib/api/tipos";
import { pedidosDoChat } from "@/test/chat";
import { aguardar, verificando } from "@/test/conversador";
import { AGORA, handlers, servidor } from "@/test/servidor";
import {
  Conversador,
  ESPERAS_DO_TURNO_EM_ANDAMENTO_MS,
  PAUSA_DA_RETOMADA_MS,
  RELEITURA_DO_TITULO_MS,
  type OpcoesDoConversador,
} from "./conversador";
import { CPF_OCULTO } from "./cpf";
import { emAndamento, mensagensVisiveis, type FaseDoTurno } from "./turno";

type Listas = InfiniteData<PaginaConversas, string | null>;

const PERGUNTA = "Quais tipos de ativo existem e quais contribuintes os usam?";
const pausa = (ms: number) => new Promise((resolver) => setTimeout(resolver, ms));

function montar(opcoes: Partial<OpcoesDoConversador> = {}) {
  definirCsrf(CSRF_MOCK);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const esperas: number[] = [];
  const aoExpirarSessao = vi.fn();
  const conversador = new Conversador({
    queryClient,
    agora: () => AGORA,
    aoExpirarSessao,
    // As esperas ficam registradas e duram quase nada.
    async esperar(ms, signal) {
      esperas.push(ms);
      await pausa(5);
      signal.throwIfAborted();
    },
    ...opcoes,
  });
  return { conversador, queryClient, esperas, aoExpirarSessao };
}

/** As fases por que o turno passa, a partir de agora. `saiu`: não está mais no Conversador. */
function acompanhar(conversador: Conversador, turnoId: string): string[] {
  const fase = () => conversador.turno(turnoId)?.fase ?? "saiu";
  const fases = [fase()];
  conversador.assinar(() => {
    if (fases.at(-1) !== fase()) fases.push(fase());
  });
  return fases;
}

/** Fase em que o turno PARA (erro, interrompida): a sondagem basta, e o acerto do cache já passou. */
const naFase = (conversador: Conversador, turnoId: string, fase: FaseDoTurno) =>
  aguardar(() => expect(conversador.turno(turnoId)?.fase).toBe(fase));
/** O turno foi respondido e a resposta passou para o cache. */
const sair = (conversador: Conversador, turnoId: string) =>
  aguardar(() => expect(conversador.turno(turnoId)).toBeNull());

async function carregarLista(queryClient: QueryClient): Promise<string[]> {
  const pagina = await api<PaginaConversas>("/v1/conversas?arquivadas=false&limite=30");
  queryClient.setQueryData<Listas>(chaves.lista(false), { pages: [pagina], pageParams: [null] });
  return pagina.itens.map((c) => c.id);
}

const idsDaLista = (queryClient: QueryClient) =>
  queryClient.getQueryData<Listas>(chaves.lista(false))?.pages.flatMap((p) => p.itens.map((c) => c.id));

async function carregarConversa(queryClient: QueryClient, id: string): Promise<Conversa> {
  const conversa = await api<Conversa>(`/v1/conversas/${id}`);
  queryClient.setQueryData(chaves.conversa(id), conversa);
  return conversa;
}

/** O que a API guarda do turno. */
async function naApi(conversaId: string, turnoId: string): Promise<string[]> {
  const conversa = await api<Conversa>(`/v1/conversas/${conversaId}`);
  return conversa.mensagens
    .filter((m) => m.turno_id === turnoId)
    .map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));
}

const recusa = (status: number, code: string) => () =>
  HttpResponse.json({ error: { code, message: "Recusado.", request_id: "req-teste" } }, { status });

describe("Conversador: um turno do começo ao fim", () => {
  it("passa pelas fases do contrato e deixa a resposta no cache da conversa, uma vez só", async () => {
    const { conversador, queryClient } = montar();
    const antes = await carregarConversa(queryClient, ID_DEMO);

    const id = conversador.enviar(`  ${PERGUNTA}  `, ID_DEMO);
    if (id === null) throw new Error("o envio foi recusado");
    const fases = acompanhar(conversador, id);
    expect(conversador.daConversa(ID_DEMO)).toMatchObject({
      fase: "pendente",
      turnoId: id,
      pergunta: PERGUNTA,
      inicio: AGORA.toISOString(),
    });

    await sair(conversador, id);
    expect(fases).toEqual(["pendente", "verificando", "recebendo", "respondida", "saiu"]);
    expect(conversador.daConversa(ID_DEMO)).toBeNull();

    const noCache = queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO));
    expect(noCache?.mensagens).toHaveLength(antes.mensagens.length + 2);
    expect(noCache?.mensagens.slice(-2)).toMatchObject([
      { turno_id: id, papel: "user", conteudo: PERGUNTA, estado: "respondida" },
      { turno_id: id, papel: "assistant" },
    ]);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("a conversa sobe ao topo da lista na hora do envio, antes de a API responder", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador, queryClient } = montar();
    const ids = await carregarLista(queryClient);
    const alvo = ids[2] ?? "";

    const id = conversador.enviar(PERGUNTA, alvo) ?? "";
    await aguardar(() => expect(idsDaLista(queryClient)?.[0]).toBe(alvo));
    expect(emAndamento(conversador.turno(id))).toBe(true);
    expect(queryClient.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens[0]?.atualizada_em).toBe(
      AGORA.toISOString(),
    );

    await sair(conversador, id);
    expect(idsDaLista(queryClient)).toEqual([alvo, ...ids.filter((outro) => outro !== alvo)]);
    expect((await api<PaginaConversas>("/v1/conversas?limite=1")).itens[0]?.id).toBe(alvo);
  });

  it("conversa nova: ganha o id, entra na lista com o título provisório e troca pelo definitivo", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 5 }));
    const pedidos = pedidosDoChat();
    const { conversador, queryClient } = montar();
    const ids = await carregarLista(queryClient);
    const titulos: string[] = [];
    queryClient.getQueryCache().subscribe(() => {
      const topo = queryClient.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens[0];
      if (!topo || ids.includes(topo.id)) return;
      const titulo = `${topo.titulo_origem}: ${topo.titulo}`;
      if (titulos.at(-1) !== titulo) titulos.push(titulo);
    });

    const id = conversador.enviar(PERGUNTA, null) ?? "";
    expect(conversador.turno(id)).toMatchObject({ fase: "pendente", conversaId: null });
    await aguardar(() => expect(conversador.turno(id)?.conversaId).toMatch(/^[0-9a-f]{32}$/));
    const conversaId = conversador.turno(id)?.conversaId ?? "";
    expect(conversador.daConversa(conversaId)?.turnoId).toBe(id);

    await sair(conversador, id);
    expect(titulos).toEqual([
      `provisorio: ${tituloProvisorio(PERGUNTA)}`,
      "automatico: Tipos de ativo por contribuinte",
    ]);
    expect(idsDaLista(queryClient)).toEqual([conversaId, ...ids]);
    expect(queryClient.getQueryData<Conversa>(chaves.conversa(conversaId))).toMatchObject({
      id: conversaId,
      titulo: "Tipos de ativo por contribuinte",
      titulo_origem: "automatico",
      mensagens: [
        { turno_id: id, papel: "user", estado: "respondida" },
        { turno_id: id, papel: "assistant" },
      ],
    });

    // O id da conversa foi gerado aqui e pedido como conversa nova. A pergunta seguinte vai só
    // com o id.
    const seguinte = conversador.enviar("E os imóveis?", conversaId) ?? "";
    await sair(conversador, seguinte);
    expect(pedidos).toEqual([
      { conversa: conversaId, turno: id, nova: true },
      { conversa: conversaId, turno: seguinte, nova: false },
    ]);
  });

  it("uma conversa tem um turno em andamento por vez, e o turno parado dá lugar ao novo", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador } = montar();
    const primeiro = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    expect(conversador.enviar("E no exterior?", ID_DEMO)).toBeNull();
    expect(conversador.enviar("   ", null)).toBeNull();

    conversador.parar(primeiro);
    await naFase(conversador, primeiro, "interrompida");
    const segundo = conversador.enviar("E no exterior?", ID_DEMO) ?? "";
    expect(conversador.turno(primeiro)).toBeNull();
    expect(conversador.daConversa(ID_DEMO)).toMatchObject({ turnoId: segundo, ordem: 2 });
    await sair(conversador, segundo);
    expect(await naApi(ID_DEMO, segundo)).toEqual(["user:respondida", "assistant"]);
  });
});

describe("Conversador: parar e cancelar", () => {
  it("parar interrompe na hora, nada mais chega, e tentar de novo responde no mesmo turno", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador } = montar();
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await verificando(conversador, id);

    conversador.parar(id);
    await naFase(conversador, id, "interrompida");
    expect(conversador.turno(id)).toMatchObject({ motivo: "usuario", tentativa: 1 });
    const fases = acompanhar(conversador, id);
    await aguardar(async () => expect(await naApi(ID_DEMO, id)).toEqual(["user:interrompida"]));
    await pausa(150);
    expect(fases).toEqual(["interrompida"]);

    expect(conversador.tentarDeNovo(id)).toBe(id);
    expect(conversador.turno(id)).toMatchObject({ fase: "pendente", tentativa: 2 });
    await sair(conversador, id);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("parar vale para a nova tentativa disparada no mesmo instante em que o erro chega", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    const { conversador } = montar();
    const id = conversador.enviar(`${PERGUNTA} #resposta_nao_gravada`, ID_DEMO) ?? "";
    // Quem escuta tenta de novo dentro do próprio aviso, antes de a primeira tentativa se encerrar.
    conversador.assinar(() => {
      if (conversador.turno(id)?.fase === "erro") conversador.tentarDeNovo(id);
    });
    await verificando(conversador, id, 2);

    conversador.parar(id);
    await naFase(conversador, id, "interrompida");
    expect(conversador.turno(id)).toMatchObject({ motivo: "usuario", tentativa: 2 });
  });

  it("parar também vale durante a espera por um turno ainda em andamento na API", async () => {
    servidor.use(http.post("*/v1/chat", recusa(409, "turno_em_andamento")));
    // A espera não termina sozinha: só o abort a encerra. Com uma espera curta, as seis passariam
    // e o turno desistiria antes de o teste olhar.
    let naEspera = (): void => undefined;
    const chegou = new Promise<void>((resolver) => (naEspera = resolver));
    const { conversador } = montar({
      esperar: (_ms, signal) =>
        new Promise<void>((_resolver, rejeitar) => {
          signal.addEventListener("abort", () => rejeitar(signal.reason as Error), { once: true });
          naEspera();
        }),
    });
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await chegou;
    expect(conversador.turno(id)?.fase).toBe("pendente");

    conversador.parar(id);
    await naFase(conversador, id, "interrompida");
    expect(conversador.turno(id)).toMatchObject({ motivo: "usuario" });
  });

  it("descartar interrompe o pedido e tira o turno, sem mais avisos", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador } = montar();
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await verificando(conversador, id);

    conversador.descartar(id);
    expect(conversador.turno(id)).toBeNull();
    expect(conversador.daConversa(ID_DEMO)).toBeNull();
    const avisos = vi.fn();
    conversador.assinar(avisos);
    await aguardar(async () => expect(await naApi(ID_DEMO, id)).toEqual(["user:interrompida"]));
    await pausa(100);
    expect(avisos).not.toHaveBeenCalled();
  });

  it("encerrar interrompe todos os turnos", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador } = montar();
    const um = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    const outro = conversador.enviar(PERGUNTA, null) ?? "";
    await verificando(conversador, um);

    conversador.encerrar();
    expect([conversador.turno(um), conversador.turno(outro)]).toEqual([null, null]);
    await aguardar(async () => expect(await naApi(ID_DEMO, um)).toEqual(["user:interrompida"]));
  });
});

describe("Conversador: erros", () => {
  it("llm_indisponivel: erro que dá para reenviar, e a pergunta aparece uma vez só", async () => {
    const { conversador, queryClient } = montar();
    await carregarConversa(queryClient, ID_DEMO);
    const id = conversador.enviar(`${PERGUNTA} #llm_indisponivel`, ID_DEMO) ?? "";
    await naFase(conversador, id, "erro");

    const turno = conversador.daConversa(ID_DEMO);
    expect(turno).toMatchObject({
      erro: { codigo: "llm_indisponivel", saida: "reenviar", tentarEmSegundos: null },
    });
    const daConversa = queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO))?.mensagens ?? [];
    expect(mensagensVisiveis(daConversa, turno, ID_DEMO).filter((m) => m.turno_id === id)).toMatchObject([
      { papel: "user", estado: "erro", erro_codigo: "llm_indisponivel" },
    ]);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:erro"]);
  });

  it("resposta_nao_gravada: tentar de novo manda o mesmo turno_id e a API responde no lugar", async () => {
    const { conversador } = montar();
    const id = conversador.enviar(`${PERGUNTA} #resposta_nao_gravada`, ID_DEMO) ?? "";
    await naFase(conversador, id, "erro");
    expect(conversador.turno(id)).toMatchObject({
      erro: { codigo: "resposta_nao_gravada", saida: "reenviar" },
      tentativa: 1,
    });

    expect(conversador.tentarDeNovo(id)).toBe(id);
    await sair(conversador, id);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("conversa que não existe mais: a lista volta ao que era, e não há o que tentar de novo", async () => {
    servidor.use(http.post("*/v1/chat", recusa(404, "conversa_nao_encontrada")));
    const { conversador, queryClient } = montar();
    const ids = await carregarLista(queryClient);
    const id = conversador.enviar(PERGUNTA, ids[2] ?? "") ?? "";
    await naFase(conversador, id, "erro");

    expect(conversador.turno(id)).toMatchObject({
      erro: { codigo: "conversa_nao_encontrada", saida: "nenhuma" },
    });
    await aguardar(() => expect(idsDaLista(queryClient)).toEqual(ids));
    expect(conversador.tentarDeNovo(id)).toBeNull();
  });

  it("sessão expirada: avisa uma vez, desfaz a lista e não tenta de novo", async () => {
    const { conversador, queryClient, aoExpirarSessao } = montar();
    const ids = await carregarLista(queryClient);
    servidor.use(...handlers("cookie"));

    const id = conversador.enviar(PERGUNTA, ids[2] ?? "") ?? "";
    await naFase(conversador, id, "erro");
    expect(conversador.turno(id)).toMatchObject({ erro: { codigo: "sessao_necessaria", saida: "entrar" } });
    await aguardar(() => expect(aoExpirarSessao).toHaveBeenCalledTimes(1));
    expect(idsDaLista(queryClient)).toEqual(ids);
    expect(conversador.tentarDeNovo(id)).toBeNull();
  });

  it("turno_divergente: a nova tentativa vai com outro turno_id", async () => {
    servidor.use(http.post("*/v1/chat", recusa(409, "turno_divergente"), { once: true }));
    const { conversador } = montar();
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await naFase(conversador, id, "erro");
    expect(conversador.turno(id)).toMatchObject({ erro: { codigo: "turno_divergente", saida: "reenviar" } });

    const outro = conversador.tentarDeNovo(id) ?? "";
    expect(outro).toMatch(/^[0-9a-f]{32}$/);
    expect(outro).not.toBe(id);
    expect(conversador.turno(id)).toBeNull();
    expect(conversador.daConversa(ID_DEMO)?.turnoId).toBe(outro);
    await sair(conversador, outro);
    expect(await naApi(ID_DEMO, outro)).toEqual(["user:respondida", "assistant"]);
    expect(await naApi(ID_DEMO, id)).toEqual([]);
  });

  it("turno_divergente na primeira pergunta: a nova tentativa troca o turno e o id da conversa", async () => {
    servidor.use(http.post("*/v1/chat", recusa(409, "turno_divergente"), { once: true }));
    const pedidos = pedidosDoChat();
    const { conversador } = montar();
    const id = conversador.enviar(PERGUNTA, null) ?? "";
    await naFase(conversador, id, "erro");

    const outro = conversador.tentarDeNovo(id) ?? "";
    expect(outro).not.toBe(id);
    await sair(conversador, outro);
    // Com outro turno, o id antigo da conversa seria recusado como existente.
    expect(pedidos).toHaveLength(2);
    expect(pedidos[1]).toMatchObject({ turno: outro, nova: true });
    expect(pedidos[1]?.conversa).toMatch(/^[0-9a-f]{32}$/);
    expect(pedidos[1]?.conversa).not.toBe(pedidos[0]?.conversa);
    expect(await naApi(pedidos[1]?.conversa ?? "", outro)).toEqual(["user:respondida", "assistant"]);
  });

  it("conversa_existente: a nova tentativa vai com outro id de conversa, no mesmo turno", async () => {
    servidor.use(http.post("*/v1/chat", recusa(409, "conversa_existente"), { once: true }));
    const pedidos = pedidosDoChat();
    const { conversador } = montar();
    const id = conversador.enviar(PERGUNTA, null) ?? "";
    await naFase(conversador, id, "erro");
    expect(conversador.turno(id)).toMatchObject({
      conversaId: null,
      erro: { codigo: "conversa_existente", saida: "reenviar" },
    });

    expect(conversador.tentarDeNovo(id)).toBe(id);
    await sair(conversador, id);
    expect(pedidos).toHaveLength(2);
    expect(pedidos[1]).toMatchObject({ turno: id, nova: true });
    expect(pedidos[1]?.conversa).toMatch(/^[0-9a-f]{32}$/);
    expect(pedidos[1]?.conversa).not.toBe(pedidos[0]?.conversa);
    expect(await naApi(pedidos[1]?.conversa ?? "", id)).toEqual(["user:respondida", "assistant"]);
  });

  it("conversa_existente: a pergunta recusada não fica ligada à conversa que já tinha aquele id", async () => {
    // Por azar, o sorteio cai no id de uma conversa que já existe. O primeiro sorteio é o do turno.
    const sorteio = vi.spyOn(crypto, "randomUUID");
    sorteio.mockImplementationOnce(() => "0a1b2c3d-4e5f-6071-8293-a4b5c6d7e8f9");
    sorteio.mockImplementationOnce(() => ID_DEMO as ReturnType<typeof crypto.randomUUID>);
    const pedidos = pedidosDoChat();
    const { conversador, queryClient } = montar();
    const id = conversador.enviar("Quais tipos de passivo existem?", null) ?? "";
    sorteio.mockRestore();
    await naFase(conversador, id, "erro");
    expect(pedidos[0]).toMatchObject({ conversa: ID_DEMO, turno: id, nova: true });
    expect(conversador.turno(id)).toMatchObject({ conversaId: null, erro: { codigo: "conversa_existente" } });

    // Quem abre a conversa que já existia não encontra nela a pergunta recusada.
    expect(conversador.daConversa(ID_DEMO)).toBeNull();
    // E a pergunta seguinte nessa conversa não leva a recusada para o cache dela.
    await carregarConversa(queryClient, ID_DEMO);
    const seguinte = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await sair(conversador, seguinte);
    const noCache = queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO))?.mensagens ?? [];
    expect(noCache.some((m) => m.turno_id === id)).toBe(false);
    expect(await naApi(ID_DEMO, id)).toEqual([]);

    // A pergunta recusada continua na tela inicial, e a nova tentativa vai com outro id de conversa.
    expect(conversador.turno(id)?.fase).toBe("erro");
    expect(conversador.tentarDeNovo(id)).toBe(id);
    await sair(conversador, id);
    const ultimo = pedidos.at(-1);
    expect(ultimo).toMatchObject({ turno: id, nova: true });
    expect(ultimo?.conversa).not.toBe(ID_DEMO);
    expect(await naApi(ultimo?.conversa ?? "", id)).toEqual(["user:respondida", "assistant"]);
  });

  it("turno_divergente na primeira pergunta: o id recusado também deixa de valer para a conversa", async () => {
    servidor.use(http.post("*/v1/chat", recusa(409, "turno_divergente"), { once: true }));
    const pedidos = pedidosDoChat();
    const { conversador } = montar();
    const id = conversador.enviar(PERGUNTA, null) ?? "";
    await naFase(conversador, id, "erro");
    expect(conversador.daConversa(pedidos[0]?.conversa ?? "")).toBeNull();
    expect(conversador.turno(id)?.fase).toBe("erro");
  });
});

describe("Conversador: retomada sem duplicar", () => {
  it("turno ainda em andamento na API (409): espera e pede de novo até ela liberar", async () => {
    const ocupado = recusa(409, "turno_em_andamento");
    servidor.use(
      http.post("*/v1/chat", ocupado, { once: true }),
      http.post("*/v1/chat", ocupado, { once: true }),
    );
    const { conversador, esperas } = montar();
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    const fases = acompanhar(conversador, id);

    await sair(conversador, id);
    expect(esperas).toEqual([1000, 2000]);
    expect(fases).toEqual(["pendente", "verificando", "recebendo", "respondida", "saiu"]);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("se a API não libera o turno, desiste depois de todas as esperas e deixa tentar de novo", async () => {
    servidor.use(http.post("*/v1/chat", recusa(409, "turno_em_andamento")));
    const { conversador, esperas } = montar();
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await naFase(conversador, id, "erro");

    expect(esperas).toEqual(ESPERAS_DO_TURNO_EM_ANDAMENTO_MS);
    expect(conversador.turno(id)).toMatchObject({
      erro: { codigo: "turno_em_andamento", saida: "reenviar" },
    });
  });

  it("conexão que fecha no meio: retoma sozinho uma vez, com o mesmo turno", async () => {
    const { conversador, esperas } = montar();
    const id = conversador.enviar(`${PERGUNTA} #queda`, ID_DEMO) ?? "";
    const fases = acompanhar(conversador, id);

    await sair(conversador, id);
    expect(esperas).toEqual([PAUSA_DA_RETOMADA_MS]);
    expect(fases).toEqual([
      "pendente",
      "verificando",
      "pendente",
      "verificando",
      "recebendo",
      "respondida",
      "saiu",
    ]);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("rede fora do ar: depois de uma retomada fica interrompido, e tentar de novo responde", async () => {
    servidor.use(http.post("*/v1/chat", () => HttpResponse.error()));
    const { conversador, esperas } = montar();
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await naFase(conversador, id, "interrompida");
    expect(conversador.turno(id)).toMatchObject({ motivo: "conexao", tentativa: 2 });
    expect(esperas).toEqual([PAUSA_DA_RETOMADA_MS]);

    servidor.resetHandlers(...handlers());
    expect(conversador.tentarDeNovo(id)).toBe(id);
    await sair(conversador, id);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("primeira pergunta que cai antes dos cabeçalhos: o reenvio leva os mesmos ids e cai na mesma conversa", async () => {
    const doMock = handlers();
    servidor.resetHandlers(...doMock);
    servidor.use(
      http.post(
        "*/v1/chat",
        async ({ request }) => {
          // A API recebe o pedido e cria a conversa, mas a resposta não chega ao navegador.
          const resposta = await getResponse(doMock, request);
          await resposta?.body?.cancel();
          return HttpResponse.error();
        },
        { once: true },
      ),
    );
    const { conversador } = montar();
    const antes = (await api<PaginaConversas>("/v1/conversas?limite=100")).itens.map((c) => c.id);
    const pedidos = pedidosDoChat();
    // O id já é conhecido: nada de procurar a conversa entre as recentes antes de reenviar.
    let leituras = 0;
    servidor.events.on("request:start", ({ request }) => {
      if (request.method === "GET" && request.url.includes("/v1/conversas")) leituras += 1;
    });

    const id = conversador.enviar(PERGUNTA, null) ?? "";
    await sair(conversador, id);
    expect(leituras).toBe(0);
    const novas = (await api<PaginaConversas>("/v1/conversas?limite=100")).itens.filter(
      (c) => !antes.includes(c.id),
    );
    expect(novas).toHaveLength(1);
    const criada = novas[0]?.id ?? "";
    expect(pedidos).toEqual([
      { conversa: criada, turno: id, nova: true },
      { conversa: criada, turno: id, nova: true },
    ]);
    expect(await naApi(criada, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("primeira pergunta que nem chegou à API: a nova tentativa cria a conversa, uma só, com o mesmo id", async () => {
    servidor.use(http.post("*/v1/chat", () => HttpResponse.error()));
    const pedidos = pedidosDoChat();
    const { conversador } = montar();
    const antes = (await api<PaginaConversas>("/v1/conversas?limite=100")).itens.length;
    const id = conversador.enviar(PERGUNTA, null) ?? "";
    await naFase(conversador, id, "interrompida");
    // A conversa só é do turno, para as telas, depois de a API confirmar que ela existe.
    expect(conversador.turno(id)?.conversaId).toBeNull();

    servidor.resetHandlers(...handlers());
    conversador.tentarDeNovo(id);
    await sair(conversador, id);
    const depois = (await api<PaginaConversas>("/v1/conversas?limite=100")).itens;
    expect(depois).toHaveLength(antes + 1);
    // A primeira tentativa, a retomada automática e a nova tentativa: sempre os mesmos ids, os
    // da conversa que acabou criada.
    const conversaId = depois[0]?.id ?? "";
    expect(pedidos).toEqual(
      Array.from({ length: 3 }, () => ({ conversa: conversaId, turno: id, nova: true })),
    );
    expect(await naApi(conversaId, id)).toEqual(["user:respondida", "assistant"]);
  });
});

describe("Conversador: pergunta com CPF", () => {
  /** CPF sintético, com dígito verificador válido: o mesmo dos testes da API. */
  const CPF = "529.982.247-25";
  const temCpf = (valor: unknown) => {
    const tudo = JSON.stringify(valor);
    return tudo.includes(CPF) || tudo.includes(CPF.replace(/\D/g, ""));
  };
  const noCache = (queryClient: QueryClient) =>
    queryClient
      .getQueryCache()
      .getAll()
      .map((consulta) => consulta.state.data);
  const daApi = async (turnoId: string) =>
    (await api<Conversa>(`/v1/conversas/${ID_DEMO}`)).mensagens.find(
      (m) => m.turno_id === turnoId && m.papel === "user",
    );

  it("a API recebe a pergunta como foi escrita; na tela e no cache o número não aparece", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador, queryClient } = montar();
    await carregarConversa(queryClient, ID_DEMO);
    await carregarLista(queryClient);

    const id = conversador.enviar(`Pendências do CPF ${CPF}?`, ID_DEMO) ?? "";
    const visiveis = () =>
      mensagensVisiveis(
        queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO))?.mensagens ?? [],
        conversador.daConversa(ID_DEMO),
        ID_DEMO,
      );
    expect(visiveis().at(-1)?.conteudo).toBe(`Pendências do CPF ${CPF_OCULTO}?`);
    await verificando(conversador, id);
    expect(temCpf(visiveis())).toBe(false);
    expect(temCpf(noCache(queryClient))).toBe(false);

    await sair(conversador, id);
    // A API recebeu o número e pôs o token dela no lugar: não ficou com a marca do navegador.
    expect((await daApi(id))?.conteudo).toMatch(/^Pendências do CPF <cpf:[0-9a-f]{64}>\?$/);
    expect(temCpf(visiveis())).toBe(false);
    expect(temCpf(noCache(queryClient))).toBe(false);
  });

  it("o turno que o Conversador entrega não tem o número, em andamento ou parado; o reenvio manda o original", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador } = montar();
    const id = conversador.enviar(`Pendências do CPF ${CPF}?`, ID_DEMO) ?? "";
    expect(conversador.turno(id)).toMatchObject({ fase: "pendente" });
    expect(temCpf([conversador.turno(id), conversador.daConversa(ID_DEMO)])).toBe(false);

    await verificando(conversador, id);
    conversador.parar(id);
    await naFase(conversador, id, "interrompida");
    expect(temCpf([conversador.turno(id), conversador.daConversa(ID_DEMO)])).toBe(false);

    expect(conversador.tentarDeNovo(id)).toBe(id);
    await sair(conversador, id);
    // A API recebeu o número de novo, e não a marca do navegador: o texto é o da primeira tentativa.
    expect((await daApi(id))?.conteudo).toMatch(/^Pendências do CPF <cpf:[0-9a-f]{64}>\?$/);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });

  it("tentar de novo manda o mesmo texto: a API reconhece o turno, sem turno_divergente", async () => {
    const { conversador, queryClient } = montar();
    await carregarConversa(queryClient, ID_DEMO);
    const id = conversador.enviar(`Pendências do CPF ${CPF}? #resposta_nao_gravada`, ID_DEMO) ?? "";
    await naFase(conversador, id, "erro");
    expect(conversador.tentarDeNovo(id)).toBe(id);
    await sair(conversador, id);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
    expect(temCpf(noCache(queryClient))).toBe(false);
  });
});

describe("Conversador: o turno parado que dá lugar a outro", () => {
  it("a pergunta dele continua na conversa enquanto a seguinte é respondida", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    const { conversador, queryClient } = montar();
    await carregarConversa(queryClient, ID_DEMO);
    const doTurno = (turnoId: string) =>
      mensagensVisiveis(
        queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO))?.mensagens ?? [],
        conversador.daConversa(ID_DEMO),
        ID_DEMO,
      )
        .filter((m) => m.turno_id === turnoId)
        .map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));

    const primeiro = conversador.enviar("Primeira pergunta?", ID_DEMO) ?? "";
    await verificando(conversador, primeiro);
    conversador.parar(primeiro);
    await naFase(conversador, primeiro, "interrompida");
    expect(doTurno(primeiro)).toEqual(["user:interrompida"]);

    const segundo = conversador.enviar("Segunda pergunta?", ID_DEMO) ?? "";
    expect(doTurno(primeiro)).toEqual(["user:interrompida"]);
    expect(doTurno(segundo)).toEqual(["user:pendente"]);
    await verificando(conversador, segundo);
    expect(doTurno(primeiro)).toEqual(["user:interrompida"]);

    await sair(conversador, segundo);
    expect(doTurno(primeiro)).toEqual(["user:interrompida"]);
    expect(doTurno(segundo)).toEqual(["user:respondida", "assistant"]);
  });
});

describe("Conversador: a API terminou o turno que a aba deu por interrompido", () => {
  it("a resposta relida aparece, e não some quando o turno parado dá lugar a outra pergunta", async () => {
    const doMock = handlers("sempre", { intervaloDoChatMs: 15 });
    servidor.resetHandlers(...doMock);
    // A API responde, e a resposta se perde no caminho: na primeira tentativa e na retomada.
    const perdida = () =>
      http.post(
        "*/v1/chat",
        async ({ request }) => {
          const resposta = await getResponse(doMock, request);
          await resposta?.text();
          return HttpResponse.error();
        },
        { once: true },
      );
    servidor.use(perdida(), perdida());
    const { conversador, queryClient } = montar();
    await carregarConversa(queryClient, ID_DEMO);
    const noCache = (turnoId: string) =>
      (queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO))?.mensagens ?? [])
        .filter((m) => m.turno_id === turnoId)
        .map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));
    const naTela = (turnoId: string) =>
      mensagensVisiveis(
        queryClient.getQueryData<Conversa>(chaves.conversa(ID_DEMO))?.mensagens ?? [],
        conversador.daConversa(ID_DEMO),
        ID_DEMO,
      )
        .filter((m) => m.turno_id === turnoId)
        .map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));

    const primeiro = conversador.enviar("Primeira pergunta?", ID_DEMO) ?? "";
    await naFase(conversador, primeiro, "interrompida");
    expect(await naApi(ID_DEMO, primeiro)).toEqual(["user:respondida", "assistant"]);
    expect(naTela(primeiro)).toEqual(["user:interrompida"]);

    // A conversa é relida (a rede voltou, a janela ganhou o foco): a resposta aparece.
    await carregarConversa(queryClient, ID_DEMO);
    expect(naTela(primeiro)).toEqual(["user:respondida", "assistant"]);

    const segundo = conversador.enviar("Segunda pergunta?", ID_DEMO) ?? "";
    expect(noCache(primeiro)).toEqual(["user:respondida", "assistant"]);
    await verificando(conversador, segundo);
    conversador.parar(segundo);
    await naFase(conversador, segundo, "interrompida");
    await pausa(30);
    expect(noCache(primeiro)).toEqual(["user:respondida", "assistant"]);
    expect(naTela(primeiro)).toEqual(["user:respondida", "assistant"]);
    expect(naTela(segundo)).toEqual(["user:interrompida"]);
  });
});

describe("Conversador: quem escuta age dentro do aviso", () => {
  it("descartar dentro do aviso do envio: o pedido nem sai", async () => {
    const pedidos = vi.fn();
    servidor.use(http.post("*/v1/chat", () => void pedidos()));
    const { conversador } = montar();
    conversador.assinar(() => {
      const turno = conversador.daConversa(ID_DEMO);
      if (turno) conversador.descartar(turno.turnoId);
    });
    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    expect(conversador.turno(id)).toBeNull();
    await pausa(60);
    expect(pedidos).not.toHaveBeenCalled();
  });

  it("tentar de novo dentro do aviso do erro: cada tentativa recusada desfaz a própria subida na lista", async () => {
    const pedidos = vi.fn();
    servidor.use(
      http.post("*/v1/chat", () => {
        pedidos();
        return recusa(503, "indisponivel")();
      }),
    );
    const { conversador, queryClient } = montar();
    const ids = await carregarLista(queryClient);
    let tentou = false;
    conversador.assinar(() => {
      const turno = conversador.daConversa(ids[2] ?? "");
      if (turno?.fase === "erro" && !tentou) {
        tentou = true;
        conversador.tentarDeNovo(turno.turnoId);
      }
    });

    const id = conversador.enviar(PERGUNTA, ids[2] ?? "") ?? "";
    await aguardar(() => expect(conversador.turno(id)).toMatchObject({ fase: "erro", tentativa: 2 }));
    expect(pedidos).toHaveBeenCalledTimes(2);
    // A API nunca abriu o turno: a conversa não subiu de verdade.
    await aguardar(() => expect(idsDaLista(queryClient)).toEqual(ids));
  });

  it("um ouvinte que lança não prende o turno nem cala os outros ouvintes", async () => {
    const falhas: unknown[] = [];
    const { conversador } = montar({ aoDefeito: (falha) => falhas.push(falha) });
    const defeito = new Error("defeito no ouvinte");
    conversador.assinar(() => {
      throw defeito;
    });
    const avisos = vi.fn();
    conversador.assinar(avisos);

    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    expect(id).not.toBe("");
    await sair(conversador, id);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
    expect(avisos.mock.calls.length).toBeGreaterThan(2);
    expect(falhas.length).toBe(avisos.mock.calls.length);
    expect(falhas[0]).toBe(defeito);
  });

  it("uma falha inesperada no meio do turno não o deixa preso: ele para, e dá para tentar de novo", async () => {
    const defeitos: unknown[] = [];
    const { conversador, queryClient } = montar({ aoDefeito: (falha) => defeitos.push(falha) });
    await carregarLista(queryClient);
    vi.spyOn(queryClient, "cancelQueries").mockRejectedValueOnce(new Error("defeito de teste"));

    const id = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await naFase(conversador, id, "interrompida");
    expect(conversador.turno(id)).toMatchObject({ motivo: "conexao" });
    expect(defeitos).toEqual([new Error("defeito de teste")]);

    expect(conversador.tentarDeNovo(id)).toBe(id);
    await sair(conversador, id);
    expect(await naApi(ID_DEMO, id)).toEqual(["user:respondida", "assistant"]);
  });
});

describe("Conversador: título que fica pronto depois do final", () => {
  it("turno que termina com o título ainda provisório: a lista é relida de novo, mais tarde", async () => {
    let chegou = (): void => undefined;
    const maisTarde = new Promise<void>((resolver) => {
      chegou = resolver;
    });
    const esperas: number[] = [];
    const { conversador, queryClient } = montar({
      async esperar(ms, signal) {
        esperas.push(ms);
        await (ms === RELEITURA_DO_TITULO_MS ? maisTarde : pausa(5));
        signal.throwIfAborted();
      },
    });
    // A lista como a tela a lê: com alguém olhando, a releitura acontece de verdade. O mock não
    // grava título depois do final; aqui é a leitura que passa a trazê-lo, como a API faria.
    const leituras = vi.fn();
    const gravado = { conversaId: "", titulo: "" };
    const observador = new InfiniteQueryObserver(queryClient, {
      queryKey: chaves.lista(false),
      queryFn: async ({ pageParam }): Promise<PaginaConversas> => {
        leituras();
        const pagina = await api<PaginaConversas>(
          `/v1/conversas?arquivadas=false&limite=30${pageParam ? `&cursor=${pageParam}` : ""}`,
        );
        const itens = pagina.itens.map((c) =>
          c.id === gravado.conversaId
            ? { ...c, titulo: gravado.titulo, titulo_origem: "automatico" as const }
            : c,
        );
        return { ...pagina, itens };
      },
      initialPageParam: null as string | null,
      getNextPageParam: (pagina: PaginaConversas) => pagina.proximo_cursor,
    });
    const largar = observador.subscribe(() => undefined);
    try {
      await aguardar(() => expect(idsDaLista(queryClient)).toBeDefined());

      // Este roteiro termina em erro, sem o título definitivo.
      const id = conversador.enviar(`${PERGUNTA} #llm_indisponivel`, null) ?? "";
      await naFase(conversador, id, "erro");
      const conversaId = conversador.turno(id)?.conversaId ?? "";
      await aguardar(() => expect(esperas).toContain(RELEITURA_DO_TITULO_MS));
      await aguardar(() => expect(queryClient.isFetching()).toBe(0));
      const titulo = () =>
        queryClient
          .getQueryData<Listas>(chaves.lista(false))
          ?.pages.flatMap((p) => p.itens)
          .find((c) => c.id === conversaId)?.titulo;
      expect(titulo()).toBe(tituloProvisorio(`${PERGUNTA} #llm_indisponivel`));

      // Enquanto isso, a API gravou o título definitivo, sem evento nenhum.
      Object.assign(gravado, { conversaId, titulo: "Título gravado depois" });
      const antes = leituras.mock.calls.length;
      chegou();
      await aguardar(() => expect(leituras.mock.calls.length).toBeGreaterThan(antes));
      await aguardar(() => expect(titulo()).toBe("Título gravado depois"));
    } finally {
      largar();
    }
  });

  it("turno que recebeu o título definitivo não pede a releitura extra", async () => {
    const { conversador, queryClient, esperas } = montar();
    await carregarLista(queryClient);
    const id = conversador.enviar(PERGUNTA, null) ?? "";
    await sair(conversador, id);
    await pausa(30);
    expect(esperas).not.toContain(RELEITURA_DO_TITULO_MS);
  });

  it("3º turno de conversa com título automático, sem evento de título: a releitura também é marcada", async () => {
    const { conversador, queryClient, esperas } = montar();
    const conversa = await carregarConversa(queryClient, ID_DEMO);
    expect(conversa.mensagens.filter((m) => m.papel === "user")).toHaveLength(1);
    await carregarLista(queryClient);

    await sair(conversador, conversador.enviar("Segunda pergunta?", ID_DEMO) ?? "");
    await aguardar(() => expect(queryClient.isFetching()).toBe(0));
    expect(esperas).not.toContain(RELEITURA_DO_TITULO_MS);

    // No 3º turno a API pode trocar o título por mudança de assunto, e gravá-lo depois do final.
    await sair(conversador, conversador.enviar("Terceira pergunta?", ID_DEMO) ?? "");
    await aguardar(() => expect(esperas).toContain(RELEITURA_DO_TITULO_MS));
  });

  it("título que a pessoa escreveu nunca pede a releitura extra", async () => {
    const MANUAL = "a7b6c9d8e0f1a25d4e3dfcebdac9b8a7";
    const { conversador, queryClient, esperas } = montar();
    const conversa = await carregarConversa(queryClient, MANUAL);
    expect(conversa.titulo_origem).toBe("manual");
    for (const pergunta of ["Segunda pergunta?", "Terceira pergunta?"]) {
      await sair(conversador, conversador.enviar(pergunta, MANUAL) ?? "");
      await aguardar(() => expect(queryClient.isFetching()).toBe(0));
    }
    await pausa(30);
    expect(esperas).not.toContain(RELEITURA_DO_TITULO_MS);
  });

  it("encerrar desiste da releitura que estava marcada", async () => {
    const { conversador, queryClient, esperas } = montar({
      esperar: (ms, signal) =>
        new Promise((resolver, rejeitar) => {
          esperas.push(ms);
          if (ms !== RELEITURA_DO_TITULO_MS) return void setTimeout(resolver, 5);
          signal.addEventListener("abort", () => rejeitar(signal.reason), { once: true });
        }),
    });
    await carregarLista(queryClient);
    const id = conversador.enviar(`${PERGUNTA} #llm_indisponivel`, null) ?? "";
    await naFase(conversador, id, "erro");
    await aguardar(() => expect(esperas).toContain(RELEITURA_DO_TITULO_MS));
    const invalidar = vi.spyOn(queryClient, "invalidateQueries");
    conversador.encerrar();
    await pausa(20);
    expect(invalidar).not.toHaveBeenCalled();
  });
});

describe("Conversador: encerrar", () => {
  it("dentro do aviso da resposta: a tentativa que terminava não repõe nada no cache", async () => {
    const { conversador, queryClient, esperas } = montar();
    await carregarLista(queryClient);
    const invalidar = vi.spyOn(queryClient, "invalidateQueries");
    let id = "";
    conversador.assinar(() => {
      if (conversador.turno(id)?.fase !== "respondida") return;
      conversador.encerrar();
      queryClient.clear();
      invalidar.mockClear();
    });
    id = conversador.enviar(PERGUNTA, null) ?? "";
    await aguardar(() => expect(conversador.turno(id)).toBeNull());
    await pausa(60);

    expect(queryClient.getQueryCache().getAll()).toEqual([]);
    expect(invalidar).not.toHaveBeenCalled();
    expect(esperas).not.toContain(RELEITURA_DO_TITULO_MS);
  });

  it("no meio da verificação: nada é relido nem marcado para depois, e o Conversador segue servindo", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    const { conversador, queryClient, esperas } = montar();
    await carregarLista(queryClient);
    const antes = idsDaLista(queryClient);
    const id = conversador.enviar(PERGUNTA, null) ?? "";
    await verificando(conversador, id);
    const invalidar = vi.spyOn(queryClient, "invalidateQueries");
    const gravar = vi.spyOn(queryClient, "setQueryData");

    conversador.encerrar();
    await pausa(80);
    expect(invalidar).not.toHaveBeenCalled();
    expect(gravar).not.toHaveBeenCalled();
    expect(esperas).not.toContain(RELEITURA_DO_TITULO_MS);
    expect(idsDaLista(queryClient)?.length).toBe((antes?.length ?? 0) + 1);

    // O mesmo Conversador volta a ser usado (o React monta, desmonta e monta de novo em desenvolvimento).
    const outro = conversador.enviar(PERGUNTA, ID_DEMO) ?? "";
    await sair(conversador, outro);
    expect(await naApi(ID_DEMO, outro)).toEqual(["user:respondida", "assistant"]);
    expect(invalidar).toHaveBeenCalled();
  });
});

describe("Conversador: encerrar com trabalho da lista pendente", () => {
  it("enviar e encerrar no mesmo instante: a conversa não sobe na lista depois da saída", async () => {
    const { conversador, queryClient } = montar();
    const antes = await carregarLista(queryClient);
    const gravar = vi.spyOn(queryClient, "setQueryData");

    conversador.enviar(PERGUNTA, antes[2] ?? "");
    conversador.encerrar();
    await pausa(50);
    expect(gravar).not.toHaveBeenCalled();
    expect(idsDaLista(queryClient)).toEqual(antes);
  });

  it("releitura que esperava uma página da lista: encerrar desiste dela, e a página chega", async () => {
    const { conversador, queryClient } = montar();
    const leituras = { total: 0, segurar: false, presas: [] as (() => void)[] };
    const observador = new InfiniteQueryObserver(queryClient, {
      queryKey: chaves.lista(false),
      queryFn: async ({ pageParam }) => {
        leituras.total += 1;
        if (leituras.segurar) await new Promise<void>((soltar) => leituras.presas.push(soltar));
        return api<PaginaConversas>(
          `/v1/conversas?arquivadas=false&limite=5${pageParam ? `&cursor=${pageParam}` : ""}`,
        );
      },
      initialPageParam: null as string | null,
      getNextPageParam: (pagina: PaginaConversas) => pagina.proximo_cursor,
    });
    const largar = observador.subscribe(() => undefined);
    try {
      await aguardar(() => expect(idsDaLista(queryClient)).toHaveLength(5));
      leituras.segurar = true;
      void observador.fetchNextPage();
      await aguardar(() => expect(leituras.presas).toHaveLength(1));

      // O turno termina com a página ainda em voo: a releitura da lista fica esperando por ela.
      const id = conversador.enviar(PERGUNTA, null) ?? "";
      await sair(conversador, id);
      const invalidar = vi.spyOn(queryClient, "invalidateQueries");
      const lidas = leituras.total;

      conversador.encerrar();
      leituras.segurar = false;
      for (const soltar of leituras.presas.splice(0)) soltar();
      await aguardar(() => expect(queryClient.isFetching()).toBe(0));
      await pausa(30);
      expect(invalidar).not.toHaveBeenCalled();
      expect(leituras.total).toBe(lidas);
      expect(queryClient.getQueryData<Listas>(chaves.lista(false))?.pages).toHaveLength(2);
    } finally {
      largar();
    }
  });

  it("desfazer da lista que esperava uma página: encerrar desiste dele também", async () => {
    // A recusa só sai quando o teste soltar: dá tempo de a página seguinte começar a ser lida.
    let recusar = (): void => undefined;
    const solta = new Promise<void>((resolver) => (recusar = resolver));
    servidor.use(
      http.post("*/v1/chat", async () => {
        await solta;
        return recusa(503, "servico_indisponivel")();
      }),
    );
    const { conversador, queryClient } = montar();
    const leituras = { total: 0, segurar: false, presas: [] as (() => void)[] };
    const observador = new InfiniteQueryObserver(queryClient, {
      queryKey: chaves.lista(false),
      queryFn: async ({ pageParam }) => {
        leituras.total += 1;
        if (leituras.segurar) await new Promise<void>((soltar) => leituras.presas.push(soltar));
        return api<PaginaConversas>(
          `/v1/conversas?arquivadas=false&limite=5${pageParam ? `&cursor=${pageParam}` : ""}`,
        );
      },
      initialPageParam: null as string | null,
      getNextPageParam: (pagina: PaginaConversas) => pagina.proximo_cursor,
    });
    const largar = observador.subscribe(() => undefined);
    try {
      await aguardar(() => expect(idsDaLista(queryClient)).toHaveLength(5));
      const terceira = idsDaLista(queryClient)?.[2] ?? "";
      const id = conversador.enviar(PERGUNTA, terceira) ?? "";
      // A lista já subiu. A página seguinte começa a ser lida antes de a recusa chegar.
      await aguardar(() => expect(idsDaLista(queryClient)?.[0]).toBe(terceira));
      leituras.segurar = true;
      void observador.fetchNextPage();
      await aguardar(() => expect(leituras.presas).toHaveLength(1));
      recusar();
      await naFase(conversador, id, "erro");
      // O desfazer já tirou a subida, e espera a página para conferir de novo.
      await aguardar(() => expect(idsDaLista(queryClient)?.[2]).toBe(terceira));
      const invalidar = vi.spyOn(queryClient, "invalidateQueries");
      const gravar = vi.spyOn(queryClient, "setQueryData");
      const lidas = leituras.total;

      conversador.encerrar();
      leituras.segurar = false;
      for (const soltar of leituras.presas.splice(0)) soltar();
      await aguardar(() => expect(queryClient.isFetching()).toBe(0));
      await pausa(30);
      expect(invalidar).not.toHaveBeenCalled();
      expect(gravar).not.toHaveBeenCalled();
      expect(leituras.total).toBe(lidas);
    } finally {
      largar();
    }
  });
});

describe("Conversador: a conversa que a primeira pergunta criou sem o navegador saber", () => {
  /**
   * O primeiro pedido chega à API e a resposta se perde antes dos cabeçalhos. Com `respondida`,
   * a API termina o turno antes da perda: a resposta fica guardada lá, sem o navegador saber.
   */
  const quedaAntesDosCabecalhos = (intervaloDoChatMs = 0, { respondida = false } = {}) => {
    const doMock = handlers("sempre", { intervaloDoChatMs });
    servidor.resetHandlers(...doMock);
    servidor.use(
      http.post(
        "*/v1/chat",
        async ({ request }) => {
          const resposta = await getResponse(doMock, request);
          if (respondida) await resposta?.text();
          else await resposta?.body?.cancel();
          return HttpResponse.error();
        },
        { once: true },
      ),
    );
  };
  /** Um Conversador em que a pausa da retomada fica presa até o teste soltar. */
  const comAPausaPresa = () => {
    let naPausa = (): void => undefined;
    let soltar = (): void => undefined;
    const chegou = new Promise<void>((resolver) => (naPausa = resolver));
    const solta = new Promise<void>((resolver) => (soltar = resolver));
    const montado = montar({
      async esperar(ms, signal) {
        if (ms === PAUSA_DA_RETOMADA_MS) {
          naPausa();
          await solta;
        } else await pausa(5);
        signal.throwIfAborted();
      },
    });
    return { ...montado, chegou, soltar: () => soltar() };
  };
  const todas = async () => (await api<PaginaConversas>("/v1/conversas?limite=100")).itens.map((c) => c.id);
  const perguntasNoCache = (queryClient: QueryClient, conversaId: string) =>
    (queryClient.getQueryData<Conversa>(chaves.conversa(conversaId))?.mensagens ?? [])
      .filter((m) => m.papel === "user")
      .map((m) => `${m.conteudo} (${m.estado})`);

  it("aberta pela lista com a primeira pergunta ainda em andamento: ela aparece na conversa, e a seguinte espera", async () => {
    quedaAntesDosCabecalhos(30);
    const { conversador, queryClient, chegou, soltar } = comAPausaPresa();
    const antes = await todas();
    const um = conversador.enviar("Primeira pergunta?", null) ?? "";
    await chegou;

    // A conversa foi criada sem o navegador saber. A lista é relida, e a pessoa abre a conversa
    // com a primeira pergunta ainda esperando para tentar de novo.
    const criada = (await todas()).find((c) => !antes.includes(c)) ?? "";
    await carregarConversa(queryClient, criada);
    expect(conversador.daConversa(criada)?.turnoId).toBe(um);
    expect(emAndamento(conversador.daConversa(criada))).toBe(true);
    expect(conversador.turno(um)?.conversaId).toBeNull();
    // Uma conversa tem um turno em andamento por vez.
    expect(conversador.enviar("Segunda pergunta?", criada)).toBeNull();
    expect(
      mensagensVisiveis(
        queryClient.getQueryData<Conversa>(chaves.conversa(criada))?.mensagens ?? [],
        conversador.daConversa(criada),
      )
        .filter((m) => m.papel === "user")
        .map((m) => `${m.conteudo} (${m.estado})`),
    ).toEqual(["Primeira pergunta? (pendente)"]);

    soltar();
    await sair(conversador, um);
    expect(await naApi(criada, um)).toEqual(["user:respondida", "assistant"]);
    expect((await todas()).filter((c) => !antes.includes(c))).toEqual([criada]);

    // Com a primeira respondida, a seguinte entra.
    const dois = conversador.enviar("Segunda pergunta?", criada) ?? "";
    await sair(conversador, dois);
    expect(await naApi(criada, dois)).toEqual(["user:respondida", "assistant"]);
    expect(perguntasNoCache(queryClient, criada)).toEqual([
      "Primeira pergunta? (respondida)",
      "Segunda pergunta? (respondida)",
    ]);
  });

  it("a API já tinha respondido a primeira pergunta: a nova tentativa só reemite, e a resposta fica", async () => {
    quedaAntesDosCabecalhos(0, { respondida: true });
    const { conversador, queryClient, chegou, soltar } = comAPausaPresa();
    const antes = await todas();
    const um = conversador.enviar("Primeira pergunta?", null) ?? "";
    await chegou;

    const criada = (await todas()).find((c) => !antes.includes(c)) ?? "";
    await carregarConversa(queryClient, criada);
    const noCache = () =>
      (queryClient.getQueryData<Conversa>(chaves.conversa(criada))?.mensagens ?? [])
        .filter((m) => m.turno_id === um)
        .map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"));
    // A pessoa abre a conversa e vê a primeira resposta.
    expect(noCache()).toEqual(["user:respondida", "assistant"]);

    soltar();
    await sair(conversador, um);
    expect(noCache()).toEqual(["user:respondida", "assistant"]);
    expect(await naApi(criada, um)).toEqual(["user:respondida", "assistant"]);
    expect((await todas()).filter((c) => !antes.includes(c))).toEqual([criada]);
  });

  /** A conversa é criada, e a primeira pergunta para: o primeiro pedido e a retomada caem. */
  const primeiraPerguntaParada = async () => {
    quedaAntesDosCabecalhos();
    servidor.use(http.post("*/v1/chat", () => HttpResponse.error(), { once: true }));
    const montado = montar();
    const antes = await todas();
    const um = montado.conversador.enviar("Primeira pergunta?", null) ?? "";
    await naFase(montado.conversador, um, "interrompida");
    const criada = (await todas()).find((c) => !antes.includes(c)) ?? "";
    await carregarConversa(montado.queryClient, criada);
    return { ...montado, antes, um, criada };
  };

  it("parada, ela dá lugar à pergunta seguinte, e as duas continuam na conversa", async () => {
    const { conversador, queryClient, antes, um, criada } = await primeiraPerguntaParada();
    // Aberta pela lista, a conversa mostra a primeira pergunta como parou, com a nova tentativa.
    expect(conversador.daConversa(criada)).toMatchObject({ turnoId: um, fase: "interrompida" });

    const dois = conversador.enviar("Segunda pergunta?", criada) ?? "";
    expect(conversador.turno(um)).toBeNull();
    expect(conversador.daConversa(criada)?.turnoId).toBe(dois);
    await sair(conversador, dois);
    expect(await naApi(criada, dois)).toEqual(["user:respondida", "assistant"]);
    expect(await naApi(criada, um)).toEqual(["user:interrompida"]);
    expect(perguntasNoCache(queryClient, criada)).toEqual([
      "Primeira pergunta? (interrompida)",
      "Segunda pergunta? (respondida)",
    ]);
    expect((await todas()).filter((c) => !antes.includes(c))).toEqual([criada]);
  });

  it("parada, tentar de novo responde no lugar, na mesma conversa", async () => {
    const { conversador, queryClient, antes, um, criada } = await primeiraPerguntaParada();
    expect(conversador.tentarDeNovo(um)).toBe(um);
    await sair(conversador, um);
    expect(conversador.daConversa(criada)).toBeNull();
    expect(await naApi(criada, um)).toEqual(["user:respondida", "assistant"]);
    expect(perguntasNoCache(queryClient, criada)).toEqual(["Primeira pergunta? (respondida)"]);
    expect((await todas()).filter((c) => !antes.includes(c))).toEqual([criada]);
  });
});
