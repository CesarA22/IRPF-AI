import { QueryClient, type InfiniteData } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { chaves } from "@/lib/api/conversas";
import type { Conversa, ConversaResumo, PaginaConversas } from "@/lib/api/tipos";
import { aplicarTitulo, gravarTurno, inserirNaLista, restaurarListas, subirNaLista } from "./cache";
import type { ResultadoDaResposta } from "./eventos";
import { avancar, mensagensDoTurno, novoTurno } from "./turno";

type Listas = InfiniteData<PaginaConversas, string | null>;

const AGORA = "2026-12-22T17:30:00.000Z";
const TURNO = "0a1b2c3d4e5f60718293a4b5c6d7e8f9";

const resumo = (id: string, extras: Partial<ConversaResumo> = {}): ConversaResumo => ({
  id,
  titulo: `Conversa ${id}`,
  titulo_origem: "automatico",
  arquivada: false,
  compartilhada: false,
  criada_em: "2026-12-01T10:00:00.000Z",
  atualizada_em: "2026-12-20T10:00:00.000Z",
  ...extras,
});

const paginas = (...itensPorPagina: ConversaResumo[][]): Listas => ({
  pages: itensPorPagina.map((itens, n) => ({
    itens,
    proximo_cursor: n + 1 < itensPorPagina.length ? String(n + 1) : null,
  })),
  pageParams: itensPorPagina.map((_, n) => (n === 0 ? null : String(n))),
});

const ids = (cliente: QueryClient, arquivadas = false) =>
  cliente.getQueryData<Listas>(chaves.lista(arquivadas))?.pages.map((p) => p.itens.map((c) => c.id));

function clienteCom(ativas: Listas, arquivadas?: Listas) {
  const cliente = new QueryClient();
  cliente.setQueryData(chaves.lista(false), ativas);
  if (arquivadas) cliente.setQueryData(chaves.lista(true), arquivadas);
  return cliente;
}

const RESULTADO: ResultadoDaResposta = {
  answer: "Resposta.",
  claims: [],
  citations: [],
  tables: [],
  verification: [],
  confidence: 0,
  abstention_reason: "fora_de_escopo",
};

const respondido = (conversaId: string) =>
  avancar(novoTurno({ turnoId: TURNO, conversaId, pergunta: "Pergunta?", ordem: 1, inicio: AGORA }), {
    tipo: "evento",
    evento: { type: "done", result: RESULTADO },
  });

describe("subirNaLista", () => {
  it("leva a conversa ao topo da primeira página, com a data nova, e mantém as demais na ordem", async () => {
    const cliente = clienteCom(paginas([resumo("a"), resumo("b")], [resumo("c"), resumo("d")]));
    await subirNaLista(cliente, "c", AGORA);
    expect(ids(cliente)).toEqual([["c", "a", "b"], ["d"]]);
    const lista = cliente.getQueryData<Listas>(chaves.lista(false));
    expect(lista?.pages[0]?.itens[0]).toMatchObject({ id: "c", atualizada_em: AGORA, titulo: "Conversa c" });
    expect(lista?.pageParams).toEqual([null, "1"]);
  });

  it("uma conversa arquivada sobe na lista das arquivadas, e a outra lista não muda", async () => {
    const ativas = paginas([resumo("a")]);
    const cliente = clienteCom(
      ativas,
      paginas([resumo("x", { arquivada: true }), resumo("y", { arquivada: true })]),
    );
    await subirNaLista(cliente, "y", AGORA);
    expect(ids(cliente, true)).toEqual([["y", "x"]]);
    expect(cliente.getQueryData(chaves.lista(false))).toBe(ativas);
  });

  it("não inventa item: conversa que não está em nenhuma página deixa a lista como estava", async () => {
    const ativas = paginas([resumo("a")]);
    const cliente = clienteCom(ativas);
    await subirNaLista(cliente, "nao-carregada", AGORA);
    expect(cliente.getQueryData(chaves.lista(false))).toBe(ativas);
  });

  it("a foto devolvida desfaz a mudança", async () => {
    const ativas = paginas([resumo("a"), resumo("b")]);
    const cliente = clienteCom(ativas);
    const foto = await subirNaLista(cliente, "b", AGORA);
    expect(ids(cliente)).toEqual([["b", "a"]]);
    restaurarListas(cliente, foto);
    expect(cliente.getQueryData(chaves.lista(false))).toEqual(ativas);
  });

  it("cancela a leitura da lista que estava em curso, para ela não sobrescrever a mudança", async () => {
    const cliente = clienteCom(paginas([resumo("a"), resumo("b")]));
    let cancelada = false;
    void cliente
      .fetchQuery({
        queryKey: chaves.lista(false),
        queryFn: ({ signal }) =>
          new Promise<never>((_, rejeitar) => {
            signal.addEventListener("abort", () => {
              cancelada = true;
              rejeitar(new Error("cancelada"));
            });
          }),
        staleTime: 0,
      })
      .catch(() => undefined);
    await subirNaLista(cliente, "b", AGORA);
    expect(cancelada).toBe(true);
    expect(ids(cliente)).toEqual([["b", "a"]]);
  });
});

describe("subirNaLista e a primeira carga", () => {
  it("não cancela a lista que ainda está na primeira carga: ela não ficaria sem dados", async () => {
    const cliente = new QueryClient();
    let cancelada = false;
    const carga = cliente.fetchQuery({
      queryKey: chaves.lista(false),
      queryFn: ({ signal }) =>
        new Promise<Listas>((resolver) => {
          signal.addEventListener("abort", () => (cancelada = true));
          setTimeout(() => resolver(paginas([resumo("a"), resumo("b")])), 20);
        }),
    });
    await subirNaLista(cliente, "b", AGORA);
    await carga;
    expect(cancelada).toBe(false);
    expect(ids(cliente)).toEqual([["a", "b"]]);
  });
});

describe("inserirNaLista", () => {
  it("põe a conversa nova no topo das ativas, uma vez só", () => {
    const cliente = clienteCom(
      paginas([resumo("a")], [resumo("b")]),
      paginas([resumo("x", { arquivada: true })]),
    );
    inserirNaLista(cliente, resumo("nova", { titulo: "Tipos de ativo", titulo_origem: "provisorio" }));
    inserirNaLista(cliente, resumo("nova"));
    expect(ids(cliente)).toEqual([["nova", "a"], ["b"]]);
    expect(ids(cliente, true)).toEqual([["x"]]);
    expect(cliente.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens[0]?.titulo).toBe(
      "Tipos de ativo",
    );
  });

  it("sem lista carregada, não cria uma lista de um item só", () => {
    const cliente = new QueryClient();
    inserirNaLista(cliente, resumo("nova"));
    expect(cliente.getQueryData(chaves.lista(false))).toBeUndefined();
  });
});

describe("aplicarTitulo", () => {
  it("troca o título na lista e na conversa aberta, com a origem certa", () => {
    const cliente = clienteCom(paginas([resumo("a", { titulo_origem: "provisorio" }), resumo("b")]));
    cliente.setQueryData(chaves.conversa("a"), { ...resumo("a"), mensagens: [], compartilhamento: null });

    aplicarTitulo(cliente, "a", "Começo da pergunta", true);
    expect(cliente.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens[0]).toMatchObject({
      titulo: "Começo da pergunta",
      titulo_origem: "provisorio",
    });

    aplicarTitulo(cliente, "a", "Tipos de ativo", false);
    expect(cliente.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens).toMatchObject([
      { id: "a", titulo: "Tipos de ativo", titulo_origem: "automatico" },
      { id: "b", titulo: "Conversa b" },
    ]);
    expect(cliente.getQueryData<Conversa>(chaves.conversa("a"))).toMatchObject({
      titulo: "Tipos de ativo",
      titulo_origem: "automatico",
    });
  });

  it("não troca o título que a pessoa deu à conversa", () => {
    const cliente = clienteCom(paginas([resumo("a", { titulo: "Meu título", titulo_origem: "manual" })]));
    cliente.setQueryData(chaves.conversa("a"), {
      ...resumo("a", { titulo: "Meu título", titulo_origem: "manual" }),
      mensagens: [],
      compartilhamento: null,
    });
    aplicarTitulo(cliente, "a", "Título do modelo", false);
    expect(cliente.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens[0]?.titulo).toBe("Meu título");
    expect(cliente.getQueryData<Conversa>(chaves.conversa("a"))).toMatchObject({
      titulo: "Meu título",
      titulo_origem: "manual",
    });
  });

  it("não cria a conversa no cache se ela não estava lá", () => {
    const cliente = clienteCom(paginas([resumo("a")]));
    aplicarTitulo(cliente, "a", "Novo", false);
    expect(cliente.getQueryData(chaves.conversa("a"))).toBeUndefined();
  });
});

describe("gravarTurno", () => {
  it("acrescenta a pergunta e a resposta à conversa aberta", () => {
    const cliente = new QueryClient();
    const antiga = mensagensDoTurno(respondido("a")).map((m) => ({
      ...m,
      id: 10 + m.id,
      turno_id: "c".repeat(32),
    }));
    cliente.setQueryData(chaves.conversa("a"), { ...resumo("a"), mensagens: antiga, compartilhamento: null });

    expect(gravarTurno(cliente, respondido("a"))).toBe(true);
    const conversa = cliente.getQueryData<Conversa>(chaves.conversa("a"));
    expect(conversa?.mensagens.map((m) => `${m.turno_id.slice(0, 2)}:${m.papel}`)).toEqual([
      "cc:user",
      "cc:assistant",
      "0a:user",
      "0a:assistant",
    ]);
    expect(conversa?.atualizada_em).toBe(AGORA);
  });

  it("troca as mensagens que a conversa já tinha do mesmo turno, sem duplicar", () => {
    const cliente = new QueryClient();
    // A página carregou com a pergunta ainda pendente, vinda do servidor.
    const pendente = { ...mensagensDoTurno(respondido("a"))[0]!, id: 4810, estado: "pendente" as const };
    cliente.setQueryData(chaves.conversa("a"), {
      ...resumo("a"),
      mensagens: [pendente],
      compartilhamento: null,
    });

    gravarTurno(cliente, respondido("a"));
    const mensagens = cliente.getQueryData<Conversa>(chaves.conversa("a"))?.mensagens ?? [];
    expect(mensagens.map((m) => m.papel)).toEqual(["user", "assistant"]);
    expect(mensagens[0]).toMatchObject({ papel: "user", estado: "respondida" });
  });

  it("conversa nova: cria a entrada no cache, com o título que chegou no turno", () => {
    const cliente = new QueryClient();
    const comTitulo = { ...respondido("nova"), titulo: { texto: "Tipos de ativo", provisorio: false } };
    expect(gravarTurno(cliente, comTitulo, { nova: true })).toBe(true);
    expect(cliente.getQueryData<Conversa>(chaves.conversa("nova"))).toMatchObject({
      id: "nova",
      titulo: "Tipos de ativo",
      titulo_origem: "automatico",
      arquivada: false,
      compartilhada: false,
      criada_em: AGORA,
      atualizada_em: AGORA,
      compartilhamento: null,
      mensagens: [{ papel: "user" }, { papel: "assistant" }],
    });
  });

  it("conversa antiga que não está no cache: não inventa uma conversa de um turno só", () => {
    const cliente = new QueryClient();
    expect(gravarTurno(cliente, respondido("a"))).toBe(false);
    expect(cliente.getQueryData(chaves.conversa("a"))).toBeUndefined();
  });
});
