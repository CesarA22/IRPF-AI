import {
  InfiniteQueryObserver,
  notifyManager,
  QueryClient,
  QueryObserver,
  type InfiniteData,
} from "@tanstack/react-query";
import { describe, expect, it, onTestFinished, vi } from "vitest";
import { chaves } from "@/lib/api/conversas";
import type { Conversa, ConversaResumo, PaginaConversas } from "@/lib/api/tipos";
import {
  aplicarEdicao,
  aplicarLugar,
  aplicarTitulo,
  conferirComALista,
  conversaNaTela,
  gravarTurno,
  inserirNaLista,
  reler,
  restaurarListas,
  subirNaLista,
} from "./cache";
import { CPF_OCULTO } from "./cpf";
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

const respondido = (conversaId: string, pergunta = "Pergunta?") =>
  avancar(novoTurno({ turnoId: TURNO, conversaId, pergunta, ordem: 1, inicio: AGORA }), {
    tipo: "evento",
    evento: { type: "done", result: RESULTADO },
  });

/** O que a leitura avisou chega à tela. Em passos, e não em tempo: com a máquina ocupada, 5 ms não bastam. */
async function assentar(): Promise<void> {
  for (let passo = 0; passo < 5; passo++) await new Promise((seguir) => setTimeout(seguir));
}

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

  it("desfazer não toca na lista em que a conversa não estava", async () => {
    const arquivadas = paginas([resumo("x", { arquivada: true })]);
    const cliente = clienteCom(paginas([resumo("a"), resumo("b")]), arquivadas);
    const foto = await subirNaLista(cliente, "b", AGORA);
    // Enquanto o pedido estava no ar, a pessoa arquivou outra conversa.
    const depois = paginas([resumo("y", { arquivada: true }), resumo("x", { arquivada: true })]);
    cliente.setQueryData(chaves.lista(true), depois);
    restaurarListas(cliente, foto);
    expect(ids(cliente)).toEqual([["a", "b"]]);
    expect(ids(cliente, true)).toEqual([["y", "x"]]);
    expect(cliente.getQueryState(chaves.lista(true))?.isInvalidated).toBe(false);
  });

  it("desfazer não sobrescreve a lista que foi relida durante o pedido", async () => {
    const cliente = clienteCom(paginas([resumo("a"), resumo("b")]));
    const foto = await subirNaLista(cliente, "b", AGORA);
    // Chegou uma leitura com uma conversa que a foto não conhece.
    cliente.setQueryData(chaves.lista(false), paginas([resumo("nova"), resumo("b"), resumo("a")]));
    restaurarListas(cliente, foto);
    expect(ids(cliente)).toEqual([["nova", "b", "a"]]);
    expect(cliente.getQueryState(chaves.lista(false))?.isInvalidated).toBe(true);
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

describe("restaurarListas com a lista paginada de verdade", () => {
  const DATA_NA_API = "2026-12-20T10:00:00.000Z";

  /**
   * A lista como a tela a lê: um `InfiniteQueryObserver` sobre uma API de duas páginas, em que
   * nada mudou (o pedido foi recusado). Com `segurar` ligado, cada leitura espera ser solta.
   */
  function listaObservada() {
    const naApi = [
      [resumo("a"), resumo("b")],
      [resumo("c"), resumo("d")],
    ];
    const cliente = new QueryClient();
    const leituras = { segurar: false, presas: [] as (() => void)[] };
    const observador = new InfiniteQueryObserver(cliente, {
      queryKey: chaves.lista(false),
      queryFn: async ({ pageParam }): Promise<PaginaConversas> => {
        if (leituras.segurar) await new Promise<void>((soltar) => leituras.presas.push(soltar));
        const n = Number(pageParam ?? 0);
        return { itens: naApi[n] ?? [], proximo_cursor: n + 1 < naApi.length ? String(n + 1) : null };
      },
      initialPageParam: null as string | null,
      getNextPageParam: (pagina: PaginaConversas) => pagina.proximo_cursor,
    });
    const largar = observador.subscribe(() => undefined);
    const soltar = () => {
      leituras.segurar = false;
      for (const presa of leituras.presas.splice(0)) presa();
    };
    const emVoo = () => vi.waitFor(() => expect(leituras.presas).toHaveLength(1));
    return { cliente, observador, leituras, largar, soltar, emVoo };
  }

  const dataDe = (cliente: QueryClient, id: string) =>
    cliente
      .getQueryData<Listas>(chaves.lista(false))
      ?.pages.flatMap((pagina) => pagina.itens)
      .find((c) => c.id === id)?.atualizada_em;
  const invalidada = (cliente: QueryClient) => cliente.getQueryState(chaves.lista(false))?.isInvalidated;
  const pausa = (ms: number) => new Promise((resolver) => setTimeout(resolver, ms));

  it("a página que chegou durante o pedido fica, e a ordem volta a ser a de antes", async () => {
    const lista = listaObservada();
    try {
      await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
      const foto = await subirNaLista(lista.cliente, "b", AGORA);
      expect(ids(lista.cliente)).toEqual([["b", "a"]]);
      await lista.observador.fetchNextPage();
      expect(ids(lista.cliente)).toEqual([
        ["b", "a"],
        ["c", "d"],
      ]);

      restaurarListas(lista.cliente, foto);
      expect(ids(lista.cliente)).toEqual([
        ["a", "b"],
        ["c", "d"],
      ]);
      expect(dataDe(lista.cliente, "b")).toBe(DATA_NA_API);
    } finally {
      lista.largar();
    }
  });

  it("a página que ainda estava em voo chega depois da recusa: ela fica, e a ordem continua a de antes", async () => {
    const lista = listaObservada();
    try {
      await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
      const foto = await subirNaLista(lista.cliente, "b", AGORA);
      lista.leituras.segurar = true;
      const pagina = lista.observador.fetchNextPage();
      await lista.emVoo();

      restaurarListas(lista.cliente, foto);
      // A ordem volta na hora, sem esperar a página.
      expect(ids(lista.cliente)).toEqual([["a", "b"]]);

      lista.soltar();
      const resultado = await pagina;
      const esperado = [
        ["a", "b"],
        ["c", "d"],
      ];
      expect(ids(lista.cliente)).toEqual(esperado);
      expect(resultado.data?.pages.map((p) => p.itens.map((c) => c.id))).toEqual(esperado);
      expect(dataDe(lista.cliente, "b")).toBe(DATA_NA_API);
      // E fica assim: nada volta a pôr a subida.
      await pausa(30);
      expect(ids(lista.cliente)).toEqual(esperado);
      expect(lista.observador.getCurrentResult().data?.pageParams).toEqual([null, "1"]);
    } finally {
      lista.largar();
    }
  });

  it("a conversa que ganhou nome com a página em voo: a ordem de antes volta com o nome novo", async () => {
    const lista = listaObservada();
    try {
      await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
      const foto = await subirNaLista(lista.cliente, "b", AGORA);
      lista.leituras.segurar = true;
      const pagina = lista.observador.fetchNextPage();
      await lista.emVoo();
      restaurarListas(lista.cliente, foto);
      aplicarEdicao(lista.cliente, resumo("b", { titulo: "Nome novo", titulo_origem: "manual" }));

      // Só a página é solta. A releitura, que vem depois dela, espera.
      lista.leituras.presas.splice(0).forEach((soltar) => soltar());
      await pagina;
      await lista.emVoo();
      expect(ids(lista.cliente)).toEqual([
        ["a", "b"],
        ["c", "d"],
      ]);
      expect(lista.cliente.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens[1]).toEqual(
        resumo("b", { titulo: "Nome novo", titulo_origem: "manual" }),
      );
    } finally {
      lista.largar();
    }
  });

  it("a leitura da página seguinte é cancelada depois da recusa: a ordem continua a de antes", async () => {
    const lista = listaObservada();
    try {
      await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
      const foto = await subirNaLista(lista.cliente, "b", AGORA);
      lista.leituras.segurar = true;
      void lista.observador.fetchNextPage();
      await lista.emVoo();

      restaurarListas(lista.cliente, foto);
      await lista.cliente.cancelQueries({ queryKey: chaves.lista(false) });
      lista.soltar();
      await pausa(30);
      expect(ids(lista.cliente)).toEqual([["a", "b"]]);
      expect(dataDe(lista.cliente, "b")).toBe(DATA_NA_API);
    } finally {
      lista.largar();
    }
  });

  it("uma releitura inteira em voo traz a ordem da API, e o desfazer não a refaz", async () => {
    const lista = listaObservada();
    try {
      await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
      const foto = await subirNaLista(lista.cliente, "b", AGORA);
      lista.leituras.segurar = true;
      const releitura = lista.observador.refetch();
      await lista.emVoo();

      restaurarListas(lista.cliente, foto);
      expect(ids(lista.cliente)).toEqual([["a", "b"]]);
      lista.soltar();
      await releitura;
      expect(ids(lista.cliente)).toEqual([["a", "b"]]);
      expect(dataDe(lista.cliente, "b")).toBe(DATA_NA_API);
      expect(invalidada(lista.cliente)).toBe(false);
    } finally {
      lista.largar();
    }
  });

  it("a tela sai da lista com a página seguinte em voo: a ordem continua a de antes", async () => {
    const lista = listaObservada();
    await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
    const foto = await subirNaLista(lista.cliente, "b", AGORA);
    lista.leituras.segurar = true;
    void lista.observador.fetchNextPage();
    await lista.emVoo();

    restaurarListas(lista.cliente, foto);
    // Sem ninguém olhando, a leitura segue até o fim e grava o que trouxe.
    lista.largar();
    lista.soltar();
    await vi.waitFor(() => expect(lista.cliente.isFetching()).toBe(0));
    await pausa(30);
    expect(ids(lista.cliente)?.[0]).toEqual(["a", "b"]);
    expect(dataDe(lista.cliente, "b")).toBe(DATA_NA_API);
  });

  it("novo envio antes de a página em voo terminar: a segunda subida vale, sobre a ordem de antes", async () => {
    const lista = listaObservada();
    try {
      await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
      const foto = await subirNaLista(lista.cliente, "b", AGORA);
      lista.leituras.segurar = true;
      void lista.observador.fetchNextPage();
      await lista.emVoo();
      restaurarListas(lista.cliente, foto);

      // A pessoa tenta de novo na mesma hora, com o relógio parado: a subida é igual à primeira.
      const outraFoto = await subirNaLista(lista.cliente, "b", AGORA);
      lista.soltar();
      await pausa(30);
      expect(ids(lista.cliente)).toEqual([["b", "a"]]);
      expect(dataDe(lista.cliente, "b")).toBe(AGORA);

      restaurarListas(lista.cliente, outraFoto);
      expect(ids(lista.cliente)).toEqual([["a", "b"]]);
      expect(dataDe(lista.cliente, "b")).toBe(DATA_NA_API);
    } finally {
      lista.largar();
    }
  });

  it("lista que mudou de outro jeito, com a página seguinte em voo: a página chega e a lista é relida", async () => {
    const lista = listaObservada();
    try {
      await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
      const foto = await subirNaLista(lista.cliente, "b", AGORA);
      // Outro turno pôs uma conversa nova na lista enquanto o pedido estava no ar.
      inserirNaLista(lista.cliente, resumo("nova"));
      lista.leituras.segurar = true;
      const pagina = lista.observador.fetchNextPage();
      await lista.emVoo();

      restaurarListas(lista.cliente, foto);
      // Pôr as páginas de antes por cima apagaria a conversa nova: a lista fica como está...
      expect(ids(lista.cliente)).toEqual([["nova", "b", "a"]]);

      lista.soltar();
      await pagina;
      // ...e, quando a página chega, é relida inteira: a ordem é a da API, com as duas páginas.
      await vi.waitFor(() =>
        expect(ids(lista.cliente)).toEqual([
          ["a", "b"],
          ["c", "d"],
        ]),
      );
      expect(dataDe(lista.cliente, "b")).toBe(DATA_NA_API);
    } finally {
      lista.largar();
    }
  });

  describe("quem pediu saiu (sinal de vida abortado)", () => {
    it("a subida não grava nada depois da espera pelo cancelamento das leituras", async () => {
      const lista = listaObservada();
      try {
        await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
        const vida = new AbortController();
        const subida = subirNaLista(lista.cliente, "b", AGORA, vida.signal);
        vida.abort();
        expect(await subida).toEqual([]);
        expect(ids(lista.cliente)).toEqual([["a", "b"]]);
      } finally {
        lista.largar();
      }
    });

    it("o desfazer que esperava a página em voo desiste: a página chega e nada mais é mexido", async () => {
      const lista = listaObservada();
      try {
        await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
        const vida = new AbortController();
        const foto = await subirNaLista(lista.cliente, "b", AGORA, vida.signal);
        lista.leituras.segurar = true;
        void lista.observador.fetchNextPage();
        await lista.emVoo();
        restaurarListas(lista.cliente, foto, vida.signal);
        const invalidar = vi.spyOn(lista.cliente, "invalidateQueries");
        const gravar = vi.spyOn(lista.cliente, "setQueryData");

        vida.abort();
        lista.soltar();
        await vi.waitFor(() => expect(ids(lista.cliente)).toHaveLength(2));
        await pausa(20);
        expect(invalidar).not.toHaveBeenCalled();
        expect(gravar).not.toHaveBeenCalled();
        expect(ids(lista.cliente)?.[1]).toEqual(["c", "d"]);
      } finally {
        lista.largar();
      }
    });

    it("a releitura que esperava a página em voo desiste, e sem o aborto ela acontece", async () => {
      for (const sair of [true, false]) {
        const lista = listaObservada();
        try {
          await vi.waitFor(() => expect(ids(lista.cliente)).toEqual([["a", "b"]]));
          lista.leituras.segurar = true;
          void lista.observador.fetchNextPage();
          await lista.emVoo();
          const vida = new AbortController();
          const invalidar = vi.spyOn(lista.cliente, "invalidateQueries");
          reler(lista.cliente, null, { vida: vida.signal });
          expect(invalidar).not.toHaveBeenCalled();

          if (sair) vida.abort();
          lista.soltar();
          await vi.waitFor(() => expect(ids(lista.cliente)).toHaveLength(2));
          await pausa(20);
          expect(invalidar.mock.calls.length, sair ? "saiu" : "ficou").toBe(sair ? 0 : 1);
        } finally {
          lista.largar();
        }
      }
    });

    it("reler e desfazer pedidos depois da saída não fazem nada", () => {
      const cliente = clienteCom(paginas([resumo("a"), resumo("b")]));
      const vida = new AbortController();
      vida.abort();
      const invalidar = vi.spyOn(cliente, "invalidateQueries");
      const gravar = vi.spyOn(cliente, "setQueryData");
      reler(cliente, "a", { vida: vida.signal });
      restaurarListas(
        cliente,
        [
          {
            chave: chaves.lista(false),
            antes: paginas([resumo("b"), resumo("a")]),
            depois: paginas([resumo("a"), resumo("b")]),
          },
        ],
        vida.signal,
      );
      expect(invalidar).not.toHaveBeenCalled();
      expect(gravar).not.toHaveBeenCalled();
    });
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

  it("um provisório atrasado não rebaixa o título definitivo que já estava lá", () => {
    const cliente = clienteCom(paginas([resumo("a", { titulo: "Tipos de ativo" })]));
    cliente.setQueryData(chaves.conversa("a"), {
      ...resumo("a", { titulo: "Tipos de ativo" }),
      mensagens: [],
      compartilhamento: null,
    });
    aplicarTitulo(cliente, "a", "Quais tipos de ativo existem", true);
    expect(cliente.getQueryData<Listas>(chaves.lista(false))?.pages[0]?.itens[0]).toMatchObject({
      titulo: "Tipos de ativo",
      titulo_origem: "automatico",
    });
    expect(cliente.getQueryData<Conversa>(chaves.conversa("a"))).toMatchObject({
      titulo: "Tipos de ativo",
      titulo_origem: "automatico",
    });

    // Outro definitivo ainda vale.
    aplicarTitulo(cliente, "a", "Ativos e contribuintes", false);
    expect(cliente.getQueryData<Conversa>(chaves.conversa("a"))?.titulo).toBe("Ativos e contribuintes");
  });

  it("não cria a conversa no cache se ela não estava lá", () => {
    const cliente = clienteCom(paginas([resumo("a")]));
    aplicarTitulo(cliente, "a", "Novo", false);
    expect(cliente.getQueryData(chaves.conversa("a"))).toBeUndefined();
  });
});

describe("aplicarEdicao", () => {
  const EDITADA = resumo("a", { titulo: "Nome da pessoa", titulo_origem: "manual" });
  const nomes = (cliente: QueryClient, arquivadas = false) =>
    cliente
      .getQueryData<Listas>(chaves.lista(arquivadas))
      ?.pages.flatMap((p) => p.itens.map((c) => `${c.titulo} (${c.titulo_origem})`));

  it("leva o nome confirmado à lista e à conversa, e mais nada muda", () => {
    const antes = paginas([resumo("b")], [resumo("a", { compartilhada: true })]);
    const cliente = clienteCom(antes, paginas([resumo("x", { arquivada: true })]));
    const aberta = { ...resumo("a"), mensagens: [], compartilhamento: null };
    cliente.setQueryData(chaves.conversa("a"), aberta);
    aplicarEdicao(cliente, EDITADA);
    expect(nomes(cliente)).toEqual(["Conversa b (automatico)", "Nome da pessoa (manual)"]);
    expect(nomes(cliente, true)).toEqual(["Conversa x (automatico)"]);
    expect(cliente.getQueryData<Listas>(chaves.lista(false))?.pages[1]?.itens[0]).toEqual({
      ...EDITADA,
      compartilhada: true,
    });
    expect(cliente.getQueryData(chaves.conversa("a"))).toEqual({
      ...aberta,
      titulo: "Nome da pessoa",
      titulo_origem: "manual",
    });
  });

  it("o título automático que chega depois não toma o lugar do nome", () => {
    const cliente = clienteCom(paginas([resumo("a", { titulo_origem: "provisorio" })]));
    aplicarEdicao(cliente, EDITADA);
    aplicarTitulo(cliente, "a", "Título do modelo", false);
    expect(nomes(cliente)).toEqual(["Nome da pessoa (manual)"]);
  });

  describe("com a lista no meio de uma leitura", () => {
    /** A lista e a conversa "a" na tela. Cada leitura espera o teste responder. */
    async function abrirTela() {
      const cliente = new QueryClient();
      const daLista: ((conversas: ConversaResumo[]) => void)[] = [];
      const daConversa: ((titulo: string) => void)[] = [];
      const lista = new InfiniteQueryObserver<PaginaConversas>(cliente, {
        queryKey: chaves.lista(false),
        queryFn: () =>
          new Promise<PaginaConversas>((resolver) =>
            daLista.push((itens) => resolver({ itens, proximo_cursor: null })),
          ),
        initialPageParam: null,
        getNextPageParam: () => null,
      });
      const conversa = new QueryObserver<Conversa>(cliente, {
        queryKey: chaves.conversa("a"),
        queryFn: () =>
          new Promise<Conversa>((resolver) =>
            daConversa.push((titulo) =>
              resolver({ ...resumo("a", { titulo }), mensagens: [], compartilhamento: null }),
            ),
          ),
      });
      // O que a tela desenha: como o `useQuery`, lê o resultado depois de cada lote de avisos.
      const vistos = { lista: [] as string[], conversa: [] as string[] };
      const anotar = (onde: string[], visto?: string) => {
        if (visto !== undefined && visto !== onde.at(-1)) onde.push(visto);
      };
      const desenhar = notifyManager.batchCalls(() => {
        const dados = lista.getCurrentResult().data as Listas | undefined;
        anotar(vistos.lista, dados?.pages[0]?.itens.map((c) => c.titulo).join(", "));
        anotar(vistos.conversa, conversa.getCurrentResult().data?.titulo);
      });
      onTestFinished(lista.subscribe(desenhar));
      onTestFinished(conversa.subscribe(desenhar));

      const responder = async <T>(leituras: ((dados: T) => void)[], dados: T) => {
        await vi.waitFor(() => expect(leituras).not.toHaveLength(0));
        // A última pedida: as de antes dela foram canceladas.
        leituras.splice(0).at(-1)!(dados);
        // O fim da leitura, e o que ele provoca, até a tela.
        await assentar();
      };
      const tela = {
        cliente,
        vistos,
        responderLista: (...conversas: ConversaResumo[]) => responder(daLista, conversas),
        responderConversa: (titulo: string) => responder(daConversa, titulo),
      };
      await tela.responderLista(resumo("a"), resumo("b"));
      await tela.responderConversa("Conversa a");
      // A leitura que fica no caminho enquanto os nomes mudam.
      void cliente.invalidateQueries({ queryKey: chaves.lista(false) });
      await vi.waitFor(() => expect(daLista).toHaveLength(1));
      return tela;
    }
    const comNome = (titulo: string, id = "a") => resumo(id, { titulo, titulo_origem: "manual" });

    it.each([[["Alfa"]], [["Alfa", "Beta"]], [["Alfa", "Beta", "Gama"]]])(
      "ela não traz de volta nenhum nome anterior, nem à lista nem à conversa: %j",
      async (seguidos) => {
        const { cliente, vistos, responderLista, responderConversa } = await abrirTela();
        for (const nome of seguidos) {
          aplicarEdicao(cliente, comNome(nome));
          await responderConversa(nome);
        }
        await responderLista(resumo("a"), resumo("b"));
        const naTela = {
          lista: ["Conversa a", ...seguidos].map((nome) => `${nome}, Conversa b`),
          conversa: ["Conversa a", ...seguidos],
        };
        expect(vistos).toEqual(naTela);
        // A lista é relida, e a partir daí vale o que a API tem.
        await responderLista(comNome("Nome de outra aba"), resumo("b"));
        naTela.lista.push("Nome de outra aba, Conversa b");
        expect(vistos).toEqual(naTela);
      },
    );

    it("vale para cada conversa que ganhou nome durante a leitura", async () => {
      const { cliente, vistos, responderLista } = await abrirTela();
      aplicarEdicao(cliente, comNome("Alfa"));
      aplicarEdicao(cliente, comNome("Um", "b"));
      aplicarEdicao(cliente, comNome("Beta"));
      await responderLista(resumo("a"), resumo("b"));
      expect(vistos.lista.at(-1)).toBe("Beta, Um");
      expect(vistos.conversa).toEqual(["Conversa a", "Beta"]);
    });

    it("quando ela termina, só a lista é acertada: a conversa pode já ter um nome mais novo", async () => {
      const { cliente, vistos, responderLista, responderConversa } = await abrirTela();
      aplicarEdicao(cliente, comNome("Alfa"));
      await responderConversa("Nome de outra aba");
      await responderLista(resumo("a"), resumo("b"));
      expect(vistos.lista.at(-1)).toBe("Alfa, Conversa b");
      expect(vistos.conversa.at(-1)).toBe("Nome de outra aba");
    });

    it("com releituras já à espera do fim dela, o nome anterior não aparece entre uma leitura e outra", async () => {
      const { cliente, vistos, responderLista } = await abrirTela();
      // Dois turnos terminaram no meio da leitura.
      reler(cliente, null);
      reler(cliente, null);
      aplicarEdicao(cliente, comNome("Alfa"));
      await responderLista(resumo("a"), resumo("b"));
      expect(vistos.lista).toEqual(["Conversa a, Conversa b", "Alfa, Conversa b"]);
      // As releituras pedidas, as dos turnos e a do nome, são uma só.
      await responderLista(comNome("Nome de outra aba"), resumo("b"));
      expect(vistos.lista.at(-1)).toBe("Nome de outra aba, Conversa b");
      expect(cliente.isFetching({ queryKey: chaves.lista(false) })).toBe(0);
    });

    it("o nome confirmado durante a releitura também vale sobre o que ela traz", async () => {
      const { cliente, vistos, responderLista } = await abrirTela();
      aplicarEdicao(cliente, comNome("Alfa"));
      await responderLista(resumo("a"), resumo("b"));
      // A releitura que o nome pediu leu a API antes do nome seguinte.
      aplicarEdicao(cliente, comNome("Beta"));
      await responderLista(comNome("Alfa"), resumo("b"));
      expect(vistos.lista).toEqual(["Conversa a, Conversa b", "Alfa, Conversa b", "Beta, Conversa b"]);
    });

    it("uma leitura cancelada, que volta ao que era antes dela, também fica com o último nome", async () => {
      const { cliente, vistos } = await abrirTela();
      aplicarEdicao(cliente, comNome("Alfa"));
      aplicarEdicao(cliente, comNome("Beta"));
      await cliente.cancelQueries({ queryKey: chaves.lista(false) });
      await vi.waitFor(() => expect(vistos.lista.at(-1)).toBe("Beta, Conversa b"));
      expect(vistos.lista).not.toContain("Alfa, Conversa b");
    });
  });
});

describe("aplicarEdicao, com a conversa no meio de uma leitura", () => {
  const EDITADA = resumo("a", { titulo: "Nome da pessoa", titulo_origem: "manual" });
  const lida = (titulo: string): Conversa => ({
    ...resumo("a", { titulo }),
    mensagens: mensagensDoTurno(respondido("a")),
    compartilhamento: null,
  });

  it.each([
    ["a primeira, que só é refeita depois de chegar", undefined, ["Nome de outra aba"]],
    ["uma releitura, que é refeita e traz o que a API tem", lida("Nome antigo"), ["Nome de outra aba"]],
  ])("%s: o nome anterior não volta, e as mensagens chegam", async (_, noCache, depois) => {
    const respostas: ((conversa: Conversa) => void)[] = [];
    const cliente = new QueryClient();
    if (noCache) cliente.setQueryData(chaves.conversa("a"), noCache);
    const observador = new QueryObserver<Conversa>(cliente, {
      queryKey: chaves.conversa("a"),
      queryFn: () => new Promise<Conversa>((responder) => respostas.push(responder)),
    });
    const vistos: string[] = [];
    const desenhar = () => {
      const titulo = observador.getCurrentResult().data?.titulo;
      if (titulo !== undefined && titulo !== vistos.at(-1)) vistos.push(titulo);
    };
    const largar = observador.subscribe(notifyManager.batchCalls(desenhar));
    expect(respostas).toHaveLength(1);

    aplicarEdicao(cliente, EDITADA);
    respostas.shift()!(lida("Nome antigo"));
    await vi.waitFor(() => expect(vistos).toEqual(["Nome da pessoa"]));
    expect(respostas).toHaveLength(depois.length);
    for (const titulo of depois) respostas.shift()!(lida(titulo));
    await vi.waitFor(() => expect(vistos).toEqual(["Nome da pessoa", ...depois]));
    expect(observador.getCurrentResult().fetchStatus).toBe("idle");
    expect(observador.getCurrentResult().data?.mensagens).toHaveLength(2);
    largar();
  });
});

describe("aplicarLugar", () => {
  const doDia = (id: string, dia: number, extras: Partial<ConversaResumo> = {}) =>
    resumo(id, { atualizada_em: `2026-12-${dia}T10:00:00.000Z`, ...extras });

  /** Uma lista na tela: o que ela mostrou, sem repetir, e quem responde às leituras dela. */
  function naTela(cliente: QueryClient, arquivadas = false) {
    const respostas: ((itens: ConversaResumo[]) => void)[] = [];
    const lista = new InfiniteQueryObserver<PaginaConversas>(cliente, {
      queryKey: chaves.lista(arquivadas),
      queryFn: () =>
        new Promise<PaginaConversas>((resolver) =>
          respostas.push((itens) => resolver({ itens, proximo_cursor: null })),
        ),
      initialPageParam: null,
      getNextPageParam: () => null,
    });
    const vistos: string[] = [];
    const desenhar = notifyManager.batchCalls(() => {
      const dados = lista.getCurrentResult().data as Listas | undefined;
      const visto = dados?.pages[0]?.itens.map((c) => c.titulo).join(", ");
      if (visto !== undefined && visto !== vistos.at(-1)) vistos.push(visto);
    });
    onTestFinished(lista.subscribe(desenhar));
    const responder = async (...itens: ConversaResumo[]) => {
      await vi.waitFor(() => expect(respostas).not.toHaveLength(0));
      respostas.shift()!(itens);
      await assentar();
    };
    return { lista, vistos, responder };
  }

  it.each([
    ["entre duas", doDia("x", 19), [["a", "x"], ["b"]]],
    ["no começo", doDia("x", 21), [["x", "a"], ["b"]]],
    ["no fim, quando não há mais antigas", doDia("x", 10), [["a"], ["b", "x"]]],
    ["na mesma data, pelo id", doDia("x", 18), [["a"], ["x", "b"]]],
    ["na mesma data, depois da de id maior", doDia("0", 18), [["a"], ["b", "0"]]],
  ])("a conversa que não estava na lista volta ao lugar dela: %s", (_, conversa, esperado) => {
    const cliente = clienteCom(paginas([doDia("a", 20)], [doDia("b", 18)]), paginas([]));
    aplicarLugar(cliente, conversa);
    expect(ids(cliente)?.flat()).toEqual(esperado.flat());
    expect(ids(cliente, true)).toEqual([[]]);
  });

  it("só entra onde a lista já foi carregada, e a que ainda está nela fica como está", () => {
    const lista = paginas([doDia("a", 20)], [doDia("b", 18)]);
    lista.pages[1]!.proximo_cursor = "2";
    const cliente = clienteCom(lista);
    aplicarLugar(cliente, doDia("x", 10));
    aplicarLugar(cliente, doDia("b", 25));
    expect(cliente.getQueryData(chaves.lista(false))).toBe(lista);
  });

  describe("a página foi carregada até a última que a API mandou nela, mesmo que essa já tenha saído", () => {
    const [a, x, alem] = [doDia("a", 20), doDia("x", 19), doDia("y", 18)];
    const sai = (cliente: QueryClient, c: ConversaResumo) => aplicarLugar(cliente, { ...c, arquivada: true });
    /** Uma página só, com outras por carregar depois dela. */
    function comMais(...itens: ConversaResumo[]) {
      const lista = paginas(itens);
      lista.pages[0]!.proximo_cursor = "2";
      return lista;
    }

    it.each([
      ["a última", [x], [x]],
      ["as duas, e volta primeiro a de cima", [a, x], [a, x]],
      ["as duas, e volta primeiro a de baixo", [x, a], [x, a]],
    ])("sai %s, e cada uma volta ao lugar dela na hora", (_, saem, voltam) => {
      const cliente = clienteCom(comMais(a, x));
      for (const conversa of saem) sai(cliente, conversa);
      expect(ids(cliente)?.flat()).toHaveLength(2 - saem.length);
      for (const conversa of voltam) aplicarLugar(cliente, conversa);
      expect(ids(cliente)).toEqual([["a", "x"]]);
    });

    it("a que está depois dela não entra", () => {
      const cliente = clienteCom(comMais(a, x));
      sai(cliente, x);
      aplicarLugar(cliente, alem);
      expect(ids(cliente)).toEqual([["a"]]);
    });

    it("também quando a última subiu com uma pergunta", async () => {
      const cliente = clienteCom(comMais(a, x));
      await subirNaLista(cliente, "x", AGORA);
      sai(cliente, a);
      aplicarLugar(cliente, a);
      aplicarLugar(cliente, alem);
      expect(ids(cliente)).toEqual([["x", "a"]]);
    });

    it("a releitura diz de novo até onde", () => {
      const cliente = clienteCom(comMais(a, x));
      sai(cliente, x);
      cliente.setQueryData(chaves.lista(false), comMais(a));
      aplicarLugar(cliente, x);
      expect(ids(cliente)).toEqual([["a"]]);
      cliente.setQueryData(chaves.lista(false), comMais(a, alem));
      aplicarLugar(cliente, x);
      expect(ids(cliente)).toEqual([["a", "x", "y"]]);
    });
  });

  it("a resposta só diz em que lista ela está: o resto da tela pode ser mais novo que a resposta", () => {
    const deAgora = { titulo: "Nome novo", titulo_origem: "manual", compartilhada: true } as const;
    const naLista = doDia("x", 21, deAgora);
    const compartilhamento = { token: "t".repeat(43), criado_em: AGORA };
    const aberta = { ...naLista, titulo: "Nome mais novo", mensagens: [], compartilhamento };
    const deAntes = doDia("x", 19, { arquivada: true });
    const arquivadas = paginas([doDia("c", 20, { arquivada: true })]);

    const cliente = clienteCom(paginas([naLista, doDia("a", 20)]), arquivadas);
    cliente.setQueryData(chaves.conversa("x"), aberta);
    aplicarLugar(cliente, deAntes);
    const itens = () => cliente.getQueryData<Listas>(chaves.lista(true))!.pages[0]!.itens;
    expect(itens()).toEqual([{ ...naLista, arquivada: true }, doDia("c", 20, { arquivada: true })]);
    expect(cliente.getQueryData(chaves.conversa("x"))).toEqual({ ...aberta, arquivada: true });
  });

  describe("com a página da conversa lendo desde antes da resposta", () => {
    const lida = (extras: Partial<Conversa> = {}): Conversa => ({
      ...doDia("x", 19, { titulo: "Nome da leitura" }),
      mensagens: mensagensDoTurno(respondido("x")),
      compartilhamento: null,
      ...extras,
    });
    const NA_LISTA = doDia("x", 19, { titulo: "Nome da lista" });

    /** A página da conversa "x" na tela: o que ela mostrou, sem repetir, e quem responde às leituras dela. */
    function paginaNaTela(cliente: QueryClient, noCache?: Conversa) {
      const leituras: { responder: (conversa: Conversa) => void; falhar: (erro: Error) => void }[] = [];
      if (noCache) cliente.setQueryData(chaves.conversa("x"), noCache);
      const pagina = new QueryObserver<Conversa>(cliente, {
        queryKey: chaves.conversa("x"),
        queryFn: () => new Promise<Conversa>((responder, falhar) => leituras.push({ responder, falhar })),
        retry: false,
      });
      const vistos: string[] = [];
      const desenhar = notifyManager.batchCalls(() => {
        const { data } = pagina.getCurrentResult();
        const visto = data && `${data.titulo}${data.arquivada ? ", arquivada" : ""}`;
        if (visto !== undefined && visto !== vistos.at(-1)) vistos.push(visto);
      });
      onTestFinished(pagina.subscribe(desenhar));
      /** A última pedida: as de antes dela foram canceladas. */
      const aUltima = async () => {
        await vi.waitFor(() => expect(leituras).not.toHaveLength(0));
        return leituras.splice(0).at(-1)!;
      };
      return {
        pagina,
        vistos,
        noAr: () => leituras.length,
        responder: async (conversa: Conversa) => {
          (await aUltima()).responder(conversa);
          await assentar();
        },
        falhar: async () => {
          (await aUltima()).falhar(new Error("503"));
          await assentar();
        },
      };
    }
    /** A conversa em uma das listas, e a outra carregada e vazia. */
    const comListas = (arquivada: boolean) => {
      const noLugar = [{ ...NA_LISTA, arquivada }];
      return clienteCom(paginas(arquivada ? [] : noLugar), paginas(arquivada ? noLugar : []));
    };
    const mudar = (cliente: QueryClient, arquivada: boolean) => {
      aplicarLugar(cliente, { ...NA_LISTA, arquivada });
      reler(cliente, "x");
    };
    const dita = (titulo: string, arquivada: boolean) => (arquivada ? `${titulo}, arquivada` : titulo);

    it.each([
      ["arquivada", true],
      ["desarquivada", false],
    ])("a primeira leitura não desfaz a mudança, e a página é relida: %s", async (_, arquivada) => {
      const cliente = comListas(!arquivada);
      const { vistos, responder, noAr } = paginaNaTela(cliente);
      mudar(cliente, arquivada);
      await responder(lida({ arquivada: !arquivada }));
      // Da leitura, ficam as mensagens e o nome. O que ela diz da lista saiu antes da mudança.
      expect(vistos).toEqual([dita("Nome da leitura", arquivada)]);
      expect(cliente.getQueryData<Conversa>(chaves.conversa("x"))?.mensagens).toHaveLength(2);
      // Outra leitura sai, uma só, e daí em diante vale o que a API tem.
      expect(noAr()).toBe(1);
      await responder(lida({ arquivada: !arquivada, titulo: "Nome de outra aba" }));
      expect(vistos.at(-1)).toBe(dita("Nome de outra aba", !arquivada));
      expect(noAr()).toBe(0);
      expect(cliente.isFetching({ queryKey: chaves.conversa("x") })).toBe(0);
    });

    it.each([
      ["arquivada, devolvida e arquivada de novo", [true, false, true]],
      ["arquivada e devolvida", [true, false]],
    ])("com mais de uma mudança no meio da leitura, vale a última: %s", async (_, mudancas) => {
      const cliente = comListas(false);
      const { vistos, responder } = paginaNaTela(cliente);
      for (const arquivada of mudancas) mudar(cliente, arquivada);
      await responder(lida({ arquivada: !mudancas.at(-1)! }));
      expect(vistos).toEqual([dita("Nome da leitura", mudancas.at(-1)!)]);
    });

    it("o nome confirmado no meio da mesma leitura também fica", async () => {
      const cliente = comListas(false);
      const { vistos, responder } = paginaNaTela(cliente);
      aplicarEdicao(cliente, { ...NA_LISTA, titulo: "Nome da pessoa", titulo_origem: "manual" });
      mudar(cliente, true);
      await responder(lida());
      expect(vistos).toEqual(["Nome da pessoa, arquivada"]);
    });

    it("a leitura que falha não é refeita sozinha, e a que a pessoa pede depois entra como vier", async () => {
      const cliente = comListas(false);
      const { pagina, vistos, responder, falhar, noAr } = paginaNaTela(cliente);
      mudar(cliente, true);
      await falhar();
      expect(pagina.getCurrentResult()).toMatchObject({ status: "error", fetchStatus: "idle" });
      expect(noAr()).toBe(0);
      // Esta saiu depois da mudança: a conversa pode ter voltado por outra aba.
      void pagina.refetch();
      await responder(lida());
      expect(vistos).toEqual(["Nome da leitura"]);
      expect(noAr()).toBe(0);
    });

    it("a tela sai da página no meio da leitura: nada é gravado, e quem voltar lê de novo", async () => {
      const cliente = comListas(false);
      const leituras: (() => void)[] = [];
      const pagina = new QueryObserver<Conversa>(cliente, {
        queryKey: chaves.conversa("x"),
        queryFn: ({ signal }) =>
          new Promise<Conversa>((responder) => {
            leituras.push(() => responder(lida()));
            signal.addEventListener("abort", () => undefined);
          }),
      });
      const sair = pagina.subscribe(() => {});
      mudar(cliente, true);
      sair();
      await assentar();
      expect(cliente.getQueryState(chaves.conversa("x"))).toMatchObject({ fetchStatus: "idle" });
      expect(cliente.getQueryData(chaves.conversa("x"))).toBeUndefined();
      expect(leituras).toHaveLength(1);
    });

    it.each([
      ["diz o mesmo", true],
      ["diz que outra aba já a devolveu", false],
    ])(
      "uma releitura em curso é refeita, e a que sai depois da mudança entra como vier: %s",
      async (_, depois) => {
        const cliente = comListas(false);
        const { vistos, responder, noAr } = paginaNaTela(cliente, lida());
        await vi.waitFor(() => expect(noAr()).toBe(1));
        await assentar();
        mudar(cliente, true);
        // A que saiu antes foi cancelada, e não chega à tela.
        expect(noAr()).toBe(2);
        await assentar();
        await responder(lida({ arquivada: depois, titulo: "Nome de outra aba" }));
        expect(vistos).toEqual([
          "Nome da leitura",
          "Nome da leitura, arquivada",
          dita("Nome de outra aba", depois),
        ]);
        // Ela saiu depois da mudança: não há por que pedir outra.
        expect(noAr()).toBe(0);
      },
    );

    it("o nome que a primeira leitura traz saiu antes da mudança: quem diz é a lista, e depois a releitura", async () => {
      const cliente = comListas(false);
      const { responder } = paginaNaTela(cliente);
      mudar(cliente, true);
      await responder(lida());
      expect(conversaNaTela(cliente, "x")).toMatchObject({ titulo: "Nome da lista", arquivada: true });
      cliente.setQueryData(chaves.lista(true), paginas([]));
      expect(conversaNaTela(cliente, "x")).toBeUndefined();
      // A leitura que saiu depois da mudança, essa diz.
      await responder(lida({ arquivada: true, titulo: "Nome de outra aba" }));
      expect(conversaNaTela(cliente, "x")?.titulo).toBe("Nome de outra aba");
    });

    describe("e a releitura pedida sem nada confirmado", () => {
      it("sai quando a primeira leitura chega, uma só, e a página mostra o que cada uma traz", async () => {
        const cliente = comListas(false);
        const { vistos, responder, noAr } = paginaNaTela(cliente);
        reler(cliente, "x");
        reler(cliente, "x");
        // O TanStack não refaz a primeira leitura a pedido.
        expect(noAr()).toBe(1);
        await responder(lida());
        expect(vistos).toEqual(["Nome da leitura"]);
        expect(noAr()).toBe(1);
        await responder(lida({ arquivada: true }));
        expect(vistos).toEqual(["Nome da leitura", "Nome da leitura, arquivada"]);
        expect(noAr()).toBe(0);
      });

      it("não sai para quem só marcou a conversa, nem para o pedido que acabou até lá", async () => {
        const cliente = comListas(false);
        const { responder, noAr } = paginaNaTela(cliente);
        const vida = new AbortController();
        reler(cliente, "x", { conversaJa: false });
        reler(cliente, "x", { vida: vida.signal });
        vida.abort();
        await responder(lida());
        expect(noAr()).toBe(0);
      });

      it("não sai se a primeira leitura falha, nem se a tela sai antes de ela chegar", async () => {
        const cliente = comListas(false);
        const { falhar, noAr } = paginaNaTela(cliente);
        reler(cliente, "x");
        await falhar();
        expect(noAr()).toBe(0);
      });

      it("a página que falhou e está parada é lida na hora, uma vez só", async () => {
        const cliente = comListas(false);
        const { falhar, responder, noAr } = paginaNaTela(cliente);
        await falhar();
        reler(cliente, "x");
        expect(noAr()).toBe(1);
        await responder(lida());
        expect(noAr()).toBe(0);
      });

      it("a de outra conversa não é pedida", async () => {
        const cliente = comListas(false);
        const { responder, noAr } = paginaNaTela(cliente);
        reler(cliente, "y");
        reler(cliente, null);
        await responder(lida());
        expect(noAr()).toBe(0);
      });
    });
  });

  describe("com ela fora das listas carregadas, o nome e o resto", () => {
    const NA_LISTA = doDia("x", 19, { titulo: "Nome da lista", titulo_origem: "manual" });
    const DA_API = doDia("x", 19, { titulo: "Nome da API", titulo_origem: "manual", compartilhada: true });
    const pagina = (titulo: string): Conversa => ({
      ...doDia("x", 19, { titulo }),
      mensagens: [],
      compartilhamento: null,
    });
    const itens = (cliente: QueryClient) =>
      cliente.getQueryData<Listas>(chaves.lista(false))!.pages[0]!.itens;
    /** A página da conversa "x" na tela, com o que já foi lido. Nenhuma leitura sai daqui. */
    function abrir(cliente: QueryClient, lida: Conversa) {
      cliente.setQueryData(chaves.conversa("x"), lida);
      const observador = new QueryObserver<Conversa>(cliente, {
        queryKey: chaves.conversa("x"),
        queryFn: () => new Promise<Conversa>(() => {}),
        staleTime: Infinity,
      });
      const fechar = observador.subscribe(() => {});
      onTestFinished(fechar);
      return fechar;
    }
    /** Só a lista principal foi carregada: arquivada, a conversa não fica em nenhuma. */
    function arquivada(aberta?: Conversa, naTela = true) {
      const cliente = clienteCom(paginas([NA_LISTA, doDia("b", 18)]));
      const fechar = aberta && abrir(cliente, aberta);
      if (!naTela) fechar?.();
      aplicarLugar(cliente, { ...NA_LISTA, arquivada: true });
      expect(ids(cliente)).toEqual([["b"]]);
      return cliente;
    }

    it("não vêm da página que a pessoa deixou: vêm da resposta, e a página só ganha a marca", () => {
      const deixada = pagina("Nome de antes");
      const cliente = arquivada(deixada, false);
      expect(cliente.getQueryData(chaves.conversa("x"))).toEqual({ ...deixada, arquivada: true });
      expect(conversaNaTela(cliente, "x")).toBeUndefined();
      aplicarLugar(cliente, DA_API);
      expect(itens(cliente)).toEqual([DA_API, doDia("b", 18)]);
      expect(cliente.getQueryData(chaves.conversa("x"))).toEqual(deixada);
    });

    it("nem da página aberta, enquanto ela diz o que já dizia quando a conversa saiu da lista", () => {
      const cliente = arquivada(pagina("Nome de antes"));
      expect(conversaNaTela(cliente, "x")).toBeUndefined();
      aplicarLugar(cliente, DA_API);
      expect(itens(cliente)[0]).toEqual(DA_API);
    });

    it("vêm da página aberta, com o que chegou a ela depois de a conversa sair", () => {
      const aberta = { ...pagina("Pergunta cortada"), titulo_origem: "provisorio" as const };
      const cliente = arquivada(aberta);
      aplicarTitulo(cliente, "x", "Título do modelo", false);
      expect(conversaNaTela(cliente, "x")).toMatchObject({ titulo: "Título do modelo", arquivada: true });
      aplicarLugar(cliente, DA_API);
      expect(itens(cliente)[0]).toEqual(doDia("x", 19, { titulo: "Título do modelo" }));
    });

    it("a página que nunca viu a conversa mudar de lista diz o nome, se está na tela", () => {
      const cliente = clienteCom(paginas([doDia("b", 18)]));
      const fechar = abrir(cliente, pagina("Nome da página"));
      expect(conversaNaTela(cliente, "x")?.titulo).toBe("Nome da página");
      fechar();
      expect(conversaNaTela(cliente, "x")).toBeUndefined();
    });

    it("de volta à lista, é a lista que diz, e a página segue com o nome dela", () => {
      const cliente = arquivada(pagina("Nome de antes"));
      aplicarLugar(cliente, DA_API);
      expect(conversaNaTela(cliente, "x")).toEqual(DA_API);
      expect(cliente.getQueryData<Conversa>(chaves.conversa("x"))?.titulo).toBe("Nome de antes");
    });
  });

  it("a arquivada volta à lista das arquivadas, só com o que a lista guarda", () => {
    const cliente = clienteCom(paginas([doDia("a", 20)]), paginas([]));
    const x = doDia("x", 19, { arquivada: true, compartilhada: true });
    aplicarLugar(cliente, { ...x, mensagens: [], compartilhamento: null } as Conversa);
    expect(ids(cliente)).toEqual([["a"]]);
    expect(cliente.getQueryData<Listas>(chaves.lista(true))?.pages[0]?.itens).toEqual([x]);
  });

  it("uma leitura feita enquanto ela não existia não a tira da lista, nem o nome novo dela", async () => {
    const cliente = new QueryClient();
    const { lista, vistos, responder } = naTela(cliente);
    await responder(doDia("a", 20), doDia("x", 19), doDia("b", 18));

    // Excluída, a lista é relida; antes de a leitura chegar, a conversa volta e ganha outro nome.
    void lista.refetch();
    aplicarLugar(cliente, doDia("x", 19));
    reler(cliente, "x");
    aplicarEdicao(cliente, doDia("x", 19, { titulo: "Nome novo", titulo_origem: "manual" }));
    await responder(doDia("a", 20), doDia("b", 18));
    expect(vistos).toEqual(["Conversa a, Conversa x, Conversa b", "Conversa a, Nome novo, Conversa b"]);
    // Depois vale o que a API tem.
    await responder(doDia("a", 20), doDia("b", 18));
    expect(vistos.at(-1)).toBe("Conversa a, Conversa b");
  });

  it("muda de lista ao arquivar e ao desarquivar, no lugar que a data pede em cada uma", () => {
    const x = doDia("x", 19);
    const cliente = clienteCom(
      paginas([doDia("a", 20), x], [doDia("b", 18)]),
      paginas([doDia("c", 17, { arquivada: true })]),
    );
    aplicarLugar(cliente, { ...x, arquivada: true });
    expect(ids(cliente)).toEqual([["a"], ["b"]]);
    expect(ids(cliente, true)).toEqual([["x", "c"]]);
    aplicarLugar(cliente, x);
    expect(ids(cliente)?.flat()).toEqual(["a", "x", "b"]);
    expect(ids(cliente, true)).toEqual([["c"]]);
  });

  it("com as duas listas sendo lidas desde antes, ela não aparece no lugar errado em nenhuma", async () => {
    const cliente = new QueryClient();
    const principal = naTela(cliente);
    await principal.responder(doDia("a", 20), doDia("x", 19));
    void principal.lista.refetch();
    const arquivadas = naTela(cliente, true);

    aplicarLugar(cliente, doDia("x", 19, { arquivada: true }));
    reler(cliente, "x");
    await principal.responder(doDia("a", 20), doDia("x", 19));
    await arquivadas.responder(doDia("c", 17));
    expect(principal.vistos).toEqual(["Conversa a, Conversa x", "Conversa a"]);
    expect(arquivadas.vistos).toEqual(["Conversa x, Conversa c"]);
  });

  it("a conversa que uma leitura deu como inexistente volta sem o erro, com o que já tinha", async () => {
    const cliente = new QueryClient();
    const conversa: Conversa = {
      ...doDia("x", 19),
      mensagens: mensagensDoTurno(respondido("x")),
      compartilhamento: null,
    };
    cliente.setQueryData(chaves.conversa("x"), conversa);
    await expect(
      cliente.fetchQuery({
        queryKey: chaves.conversa("x"),
        queryFn: () => Promise.reject(new Error("404")),
        retry: false,
      }),
    ).rejects.toThrow("404");
    expect(cliente.getQueryState(chaves.conversa("x"))?.status).toBe("error");

    aplicarLugar(cliente, doDia("x", 19, { arquivada: true }));
    expect(cliente.getQueryState(chaves.conversa("x"))).toMatchObject({ status: "success", error: null });
    expect(cliente.getQueryData(chaves.conversa("x"))).toEqual({ ...conversa, arquivada: true });
    // Uma conversa que não estava aberta não nasce daqui.
    aplicarLugar(cliente, doDia("y", 19));
    expect(cliente.getQueryData(chaves.conversa("y"))).toBeUndefined();
  });
});

describe("conferirComALista", () => {
  type Titulo = Pick<ConversaResumo, "titulo" | "titulo_origem">;
  const PROVISORIO: Titulo = { titulo: "Pergunta cortada", titulo_origem: "provisorio" };
  const AUTOMATICO: Titulo = { titulo: "Título do modelo", titulo_origem: "automatico" };
  const OUTRO_AUTOMATICO: Titulo = { titulo: "Título refeito", titulo_origem: "automatico" };
  const MANUAL: Titulo = { titulo: "Nome da pessoa", titulo_origem: "manual" };
  const OUTRO_MANUAL: Titulo = { titulo: "Nome de outra aba", titulo_origem: "manual" };
  const MENSAGENS = mensagensDoTurno(respondido("a"));
  const lida = (titulo: Titulo): Conversa => ({
    ...resumo("a", titulo),
    mensagens: MENSAGENS,
    compartilhamento: null,
  });

  it.each([
    ["o nome da pessoa vale sobre o automático", MANUAL, AUTOMATICO, MANUAL],
    ["entre dois nomes da pessoa, fica o da lista", MANUAL, OUTRO_MANUAL, MANUAL],
    ["entre dois automáticos, fica o da lista", OUTRO_AUTOMATICO, AUTOMATICO, OUTRO_AUTOMATICO],
    ["o automático vale sobre o provisório", AUTOMATICO, PROVISORIO, AUTOMATICO],
    ["o nome que só a página tem vale sobre o automático da lista", AUTOMATICO, MANUAL, MANUAL],
    ["o automático que só a página tem vale sobre o provisório", PROVISORIO, AUTOMATICO, AUTOMATICO],
  ])("%s, com as mensagens da página", (_, daLista, daPagina, esperado) => {
    const cliente = clienteCom(paginas([resumo("b")], [resumo("a", daLista)]));
    const { conversa, emDuvida } = conferirComALista(cliente, lida(daPagina));
    expect(conversa).toEqual({ ...lida(daPagina), ...esperado });
    expect(emDuvida).toBe(true);
  });

  it.each([
    ["o título é o mesmo", AUTOMATICO, AUTOMATICO, AUTOMATICO],
    ["o título que vale é o da página", AUTOMATICO, MANUAL, MANUAL],
    ["o título que vale é o da lista", MANUAL, AUTOMATICO, MANUAL],
  ])("quem diz se ela está arquivada é a lista: %s", (_, daLista, daPagina, esperado) => {
    const cliente = clienteCom(paginas([]), paginas([resumo("a", { ...daLista, arquivada: true })]));
    expect(conferirComALista(cliente, lida(daPagina))).toEqual({
      conversa: { ...lida(esperado), arquivada: true },
      emDuvida: true,
    });
  });

  it("sem lista, com o mesmo título ou com o lugar dela por carregar, a página entra como veio", () => {
    const conversa = lida(MANUAL);
    const semDuvida = { conversa, emDuvida: false };
    const comMaisPaginas = paginas([resumo("b")]);
    comMaisPaginas.pages[0]!.proximo_cursor = "1";
    expect(conferirComALista(new QueryClient(), conversa)).toEqual(semDuvida);
    expect(conferirComALista(clienteCom(paginas([resumo("a", MANUAL)])), conversa)).toEqual(semDuvida);
    expect(conferirComALista(clienteCom(comMaisPaginas), conversa)).toEqual(semDuvida);
  });

  it("fora da lista em que a página diz que ela está, a página entra como veio, e as duas são relidas", () => {
    const conversa = lida(MANUAL);
    const fora = clienteCom(paginas([resumo("b")]));
    expect(conferirComALista(fora, conversa)).toEqual({ conversa, emDuvida: true });
    // A outra lista não foi carregada: não há com o que comparar.
    const arquivada = { ...conversa, arquivada: true };
    expect(conferirComALista(fora, arquivada)).toEqual({ conversa: arquivada, emDuvida: false });
  });

  it("a última da página carregada, que já saiu dela, também é relida", () => {
    const conversa = lida(MANUAL);
    const comMaisPaginas = paginas([resumo("b"), resumo("a", MANUAL)]);
    comMaisPaginas.pages[0]!.proximo_cursor = "2";
    const cliente = clienteCom(comMaisPaginas);
    aplicarLugar(cliente, resumo("a", { arquivada: true }));
    expect(ids(cliente)).toEqual([["b"]]);
    expect(conferirComALista(cliente, conversa)).toEqual({ conversa, emDuvida: true });
  });

  it("com o mesmo título e a lista por reler, ou no meio de uma leitura, o nome fica em dúvida", async () => {
    const conversa = lida(MANUAL);
    const emDuvida = { conversa, emDuvida: true };
    const porReler = clienteCom(paginas([resumo("a", MANUAL)]));
    await porReler.invalidateQueries({ queryKey: chaves.lista(false) });
    expect(conferirComALista(porReler, conversa)).toEqual(emDuvida);

    const lendo = clienteCom(paginas([resumo("a", MANUAL)]));
    void lendo.prefetchInfiniteQuery({
      queryKey: chaves.lista(false),
      queryFn: () => new Promise<PaginaConversas>(() => {}),
      initialPageParam: null as string | null,
      getNextPageParam: () => null,
    });
    expect(conferirComALista(lendo, conversa)).toEqual(emDuvida);
  });

  it("a outra lista por reler não põe a conversa em dúvida", async () => {
    // A que não está à vista fica marcada até alguém abri-la.
    const conversa = lida(MANUAL);
    const cliente = clienteCom(paginas([resumo("a", MANUAL)]));
    cliente.setQueryData(chaves.lista(true), paginas([resumo("c")]));
    await cliente.invalidateQueries({ queryKey: chaves.lista(true) });
    expect(conferirComALista(cliente, conversa)).toEqual({ conversa, emDuvida: false });
  });
});

describe("gravarTurno", () => {
  it("a conversa nova entra com o nome que a pessoa deu durante a primeira resposta", () => {
    const cliente = clienteCom(paginas([resumo("a", { titulo: "Nome da pessoa", titulo_origem: "manual" })]));
    const turno = avancar(respondido("a"), {
      tipo: "evento",
      evento: { type: "title", title: "Título do modelo", provisional: false },
    });
    expect(gravarTurno(cliente, turno, { nova: true })).toBe(true);
    expect(cliente.getQueryData<Conversa>(chaves.conversa("a"))).toMatchObject({
      titulo: "Nome da pessoa",
      titulo_origem: "manual",
    });
  });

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

  describe("pergunta com CPF", () => {
    /** CPF sintético, com dígito verificador válido: o mesmo dos testes da API. */
    const CPF = "529.982.247-25";
    const ESCRITA = `Pendências do CPF ${CPF}?`;
    const DA_API = `Pendências do CPF <cpf:${"ab12".repeat(16)}>?`;
    const temCpf = (cliente: QueryClient) => {
      const tudo = JSON.stringify(
        cliente
          .getQueryCache()
          .getAll()
          .map((consulta) => consulta.state.data),
      );
      return tudo.includes(CPF) || tudo.includes(CPF.replace(/\D/g, ""));
    };

    it("o número não entra no cache: a pergunta é gravada com o CPF oculto", () => {
      const cliente = new QueryClient();
      cliente.setQueryData(chaves.conversa("a"), { ...resumo("a"), mensagens: [], compartilhamento: null });
      gravarTurno(cliente, respondido("a", ESCRITA));
      const mensagens = cliente.getQueryData<Conversa>(chaves.conversa("a"))?.mensagens ?? [];
      expect(mensagens[0]?.conteudo).toBe(`Pendências do CPF ${CPF_OCULTO}?`);
      expect(temCpf(cliente)).toBe(false);
    });

    it("nem na conversa nova", () => {
      const cliente = new QueryClient();
      gravarTurno(cliente, respondido("nova", ESCRITA), { nova: true });
      expect(cliente.getQueryData<Conversa>(chaves.conversa("nova"))?.mensagens[0]?.conteudo).toBe(
        `Pendências do CPF ${CPF_OCULTO}?`,
      );
      expect(temCpf(cliente)).toBe(false);
    });

    it("a pergunta que a API guardou, e que a conversa já tinha, fica como a API a guardou", () => {
      const cliente = new QueryClient();
      const guardada = {
        ...mensagensDoTurno(respondido("a"))[0]!,
        id: 4810,
        conteudo: DA_API,
        estado: "pendente" as const,
      };
      cliente.setQueryData(chaves.conversa("a"), {
        ...resumo("a"),
        mensagens: [guardada],
        compartilhamento: null,
      });

      gravarTurno(cliente, respondido("a", ESCRITA));
      const mensagens = cliente.getQueryData<Conversa>(chaves.conversa("a"))?.mensagens ?? [];
      expect(mensagens.map((m) => m.papel)).toEqual(["user", "assistant"]);
      expect(mensagens[0]).toMatchObject({ id: 4810, conteudo: DA_API, estado: "respondida" });
      expect(temCpf(cliente)).toBe(false);
    });
  });

  it("o turno parado não apaga a resposta que a conversa já tem dele", () => {
    const cliente = new QueryClient();
    cliente.setQueryData(chaves.conversa("a"), {
      ...resumo("a"),
      mensagens: mensagensDoTurno(respondido("a")),
      compartilhamento: null,
    });
    const parado = avancar(
      novoTurno({ turnoId: TURNO, conversaId: "a", pergunta: "Pergunta?", ordem: 1, inicio: AGORA }),
      { tipo: "interrompido", motivo: "conexao" },
    );

    expect(gravarTurno(cliente, parado)).toBe(true);
    const mensagens = cliente.getQueryData<Conversa>(chaves.conversa("a"))?.mensagens ?? [];
    expect(mensagens.map((m) => (m.papel === "user" ? `user:${m.estado}` : "assistant"))).toEqual([
      "user:respondida",
      "assistant",
    ]);
  });

  it("conversa antiga que não está no cache: não inventa uma conversa de um turno só", () => {
    const cliente = new QueryClient();
    expect(gravarTurno(cliente, respondido("a"))).toBe(false);
    expect(cliente.getQueryData(chaves.conversa("a"))).toBeUndefined();
  });
});
