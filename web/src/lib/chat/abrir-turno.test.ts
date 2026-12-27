import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { quadro, transmitir } from "../../../mocks/chat.ts";
import { ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { ErroApi, api, definirCsrf } from "@/lib/api/cliente";
import type { Conversa, PaginaConversas } from "@/lib/api/tipos";
import { handlers, servidor } from "@/test/servidor";
import { abrirTurno } from "./abrir-turno";
import type { EventoChat } from "./eventos";

const TURNO = "0a1b2c3d4e5f60718293a4b5c6d7e8f9";
const OUTRA_CONVERSA = "f0e1d2c3b4a5f6e7d8c9b0a1f2e3d4c5";
const INEXISTENTE = "0f1e2d3c4b5a69788796a5b4c3d2e1f0";
const PERGUNTA = "Quais tipos de ativo existem e quais contribuintes os usam?";
/** CPF sintético, o mesmo dos testes da API. */
const CPF = "529.982.247-25";
const SO_DIGITOS = CPF.replace(/\D/g, "");

async function todos(eventos: AsyncIterable<EventoChat>): Promise<EventoChat[]> {
  const vistos: EventoChat[] = [];
  for await (const evento of eventos) vistos.push(evento);
  return vistos;
}

/** Uma resposta SSE feita à mão, para os casos que o mock do contrato não produz. */
function sse(corpo: BodyInit, headers: Record<string, string> = {}) {
  return new HttpResponse(corpo, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "X-Conversation-ID": ID_DEMO,
      "X-Turno-ID": TURNO,
      ...headers,
    },
  });
}

describe("abrirTurno", () => {
  it("manda a pergunta com o turno_id e o token de CSRF, pelo proxy /api", async () => {
    let visto: { url: string; csrf: string | null; aceita: string | null; corpo: unknown } | null = null;
    servidor.use(
      http.post("*/v1/chat", async ({ request }) => {
        visto = {
          url: new URL(request.url).pathname,
          csrf: request.headers.get("x-csrf-token"),
          aceita: request.headers.get("accept"),
          corpo: await request.json(),
        };
        return sse(quadro({ type: "error", code: "erro_interno", message: "x" }));
      }),
    );
    definirCsrf(CSRF_MOCK);
    await todos((await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO })).eventos);
    expect(visto).toEqual({
      url: "/api/v1/chat",
      csrf: CSRF_MOCK,
      aceita: "text/event-stream",
      corpo: { question: PERGUNTA, conversation_id: ID_DEMO, turno_id: TURNO },
    });
  });

  it("na primeira pergunta não manda conversation_id e devolve o que a API criou", async () => {
    let corpo: Record<string, unknown> = {};
    servidor.use(
      http.post("*/v1/chat", async ({ request }) => {
        corpo = (await request.json()) as Record<string, unknown>;
        return sse(quadro({ type: "error", code: "erro_interno", message: "x" }), {
          "X-Conversation-ID": OUTRA_CONVERSA,
        });
      }),
    );
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: null, turnoId: TURNO });
    expect("conversation_id" in corpo).toBe(false);
    expect(turno.conversaId).toBe(OUTRA_CONVERSA);
    expect(turno.turnoId).toBe(TURNO);
    await todos(turno.eventos);
  });

  it("na primeira pergunta com o id gerado aqui, manda o conversation_id com nova_conversa", async () => {
    let corpo: Record<string, unknown> = {};
    servidor.use(
      http.post("*/v1/chat", async ({ request }) => {
        corpo = (await request.json()) as Record<string, unknown>;
        return sse(quadro({ type: "error", code: "erro_interno", message: "x" }), {
          "X-Conversation-ID": OUTRA_CONVERSA,
        });
      }),
    );
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({
      pergunta: PERGUNTA,
      conversaId: OUTRA_CONVERSA,
      novaConversa: true,
      turnoId: TURNO,
    });
    expect(corpo).toEqual({
      question: PERGUNTA,
      conversation_id: OUTRA_CONVERSA,
      turno_id: TURNO,
      nova_conversa: true,
    });
    expect(turno.conversaId).toBe(OUTRA_CONVERSA);
    await todos(turno.eventos);
  });

  it("entrega os eventos do contrato na ordem, terminando no done", async () => {
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: null, turnoId: TURNO });
    const eventos = await todos(turno.eventos);
    const tipos = eventos.map((e) => e.type);
    expect(tipos.slice(0, 6)).toEqual(["title", "status", "status", "status", "citations", "verification"]);
    expect(tipos.at(-1)).toBe("done");
    expect(tipos.at(-2)).toBe("title");
    expect(tipos.filter((t) => t === "done" || t === "error")).toHaveLength(1);

    const fim = eventos.at(-1);
    const texto = eventos.flatMap((e) => (e.type === "token" ? [e.text] : [])).join("");
    expect(fim?.type === "done" && fim.result.answer).toBe(texto);
  });

  it("para no evento final: o que vier depois dele não é entregue", async () => {
    servidor.use(
      http.post("*/v1/chat", () =>
        sse(
          quadro({ type: "error", code: "llm_indisponivel", message: "Sem crédito." }) +
            quadro({ type: "token", text: "sobra" }) +
            quadro({ type: "done", result: {} }),
        ),
      ),
    );
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO });
    expect(await todos(turno.eventos)).toEqual([
      { type: "error", code: "llm_indisponivel", message: "Sem crédito." },
    ]);
  });

  it("pula o evento de tipo desconhecido e termina sem final quando a conexão fecha antes", async () => {
    servidor.use(
      http.post("*/v1/chat", () =>
        sse(quadro({ type: "novidade", x: 1 }) + quadro({ type: "status", stage: "roteando", route: null })),
      ),
    );
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO });
    expect(await todos(turno.eventos)).toEqual([{ type: "status", stage: "roteando", route: null }]);
  });

  it("os erros anteriores ao stream saem como ErroApi, com o código da API", async () => {
    definirCsrf(CSRF_MOCK);
    await expect(
      abrirTurno({ pergunta: PERGUNTA, conversaId: INEXISTENTE, turnoId: TURNO }),
    ).rejects.toMatchObject({ status: 404, codigo: "conversa_nao_encontrada" });

    await todos((await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO })).eventos);
    await expect(
      abrirTurno({ pergunta: "Outra pergunta", conversaId: ID_DEMO, turnoId: TURNO }),
    ).rejects.toMatchObject({ status: 409, codigo: "turno_divergente" });

    await expect(
      abrirTurno({ pergunta: "x".repeat(2001), conversaId: ID_DEMO, turnoId: TURNO.replace("0a", "0b") }),
    ).rejects.toMatchObject({ status: 422, codigo: "validation_error" });
  });

  it("o mesmo turno_id ainda em andamento dá 409 turno_em_andamento", async () => {
    // Com pausa entre os eventos, o primeiro stream ainda está aberto quando o segundo pedido chega.
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 20 }));
    definirCsrf(CSRF_MOCK);
    const primeiro = await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO });
    await expect(
      abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO }),
    ).rejects.toMatchObject({ status: 409, codigo: "turno_em_andamento" });
    await todos(primeiro.eventos);
  });

  it("reenviar a mesma pergunta com o mesmo turno_id reemite a resposta, sem duplicar a mensagem", async () => {
    definirCsrf(CSRF_MOCK);
    const pedido = { pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO };
    const primeira = await todos((await abrirTurno(pedido)).eventos);
    const segunda = await todos((await abrirTurno(pedido)).eventos);
    expect(segunda.map((e) => e.type)).toEqual(["citations", "verification", "token", "done"]);
    expect(segunda.at(-1)).toEqual(primeira.at(-1));

    const conversa = await (await fetch(`/api/v1/conversas/${ID_DEMO}`)).json();
    const doTurno = conversa.mensagens.filter((m: { turno_id: string }) => m.turno_id === TURNO);
    expect(doTurno.map((m: { papel: string }) => m.papel)).toEqual(["user", "assistant"]);
  });

  it("sem sessão, falha com 401 sessao_necessaria", async () => {
    servidor.use(...handlers("cookie"));
    definirCsrf(CSRF_MOCK);
    await expect(abrirTurno({ pergunta: PERGUNTA, conversaId: null, turnoId: TURNO })).rejects.toMatchObject({
      status: 401,
      codigo: "sessao_necessaria",
    });
  });

  it("renova o token de CSRF e repete uma vez, como nas outras mutações", async () => {
    definirCsrf(null);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: null, turnoId: TURNO });
    expect((await todos(turno.eventos)).at(-1)?.type).toBe("done");
  });

  it("recusa a resposta que não é um stream ou que troca o turno ou a conversa", async () => {
    definirCsrf(CSRF_MOCK);
    const pedido = { pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO };
    const invalida = { status: 200, codigo: "resposta_invalida" };

    servidor.use(http.post("*/v1/chat", () => HttpResponse.json({ ok: true })));
    await expect(abrirTurno(pedido)).rejects.toMatchObject(invalida);

    // O tipo é comparado inteiro: um prefixo igual não basta.
    servidor.use(http.post("*/v1/chat", () => sse("", { "Content-Type": "text/event-stream-other" })));
    await expect(abrirTurno(pedido)).rejects.toMatchObject(invalida);

    servidor.use(http.post("*/v1/chat", () => sse("", { "X-Turno-ID": TURNO.replace("0a", "0c") })));
    await expect(abrirTurno(pedido)).rejects.toMatchObject(invalida);

    servidor.use(http.post("*/v1/chat", () => sse("", { "X-Conversation-ID": OUTRA_CONVERSA })));
    await expect(abrirTurno(pedido)).rejects.toMatchObject(invalida);

    servidor.use(http.post("*/v1/chat", () => sse("", { "X-Conversation-ID": "nao-e-um-id" })));
    await expect(abrirTurno({ ...pedido, conversaId: null })).rejects.toBeInstanceOf(ErroApi);
  });

  it("aceita o tipo do stream em outra caixa e com parâmetros", async () => {
    servidor.use(
      http.post("*/v1/chat", () =>
        sse(quadro({ type: "error", code: "erro_interno", message: "x" }), {
          "Content-Type": "Text/Event-Stream ; charset=UTF-8",
        }),
      ),
    );
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO });
    expect((await todos(turno.eventos)).map((e) => e.type)).toEqual(["error"]);
  });

  it("evento fora do contrato interrompe a leitura com EventoInvalido", async () => {
    servidor.use(http.post("*/v1/chat", () => sse(quadro({ type: "token", text: 7 }))));
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO });
    await expect(todos(turno.eventos)).rejects.toMatchObject({ name: "EventoInvalido" });
  });

  it("abortar o pedido interrompe a leitura com AbortError", async () => {
    const codificador = new TextEncoder();
    servidor.use(
      http.post("*/v1/chat", () =>
        sse(
          new ReadableStream<Uint8Array>({
            start(controle) {
              // Um evento sai e a conexão fica aberta, como um turno em andamento.
              controle.enqueue(
                codificador.encode(quadro({ type: "status", stage: "roteando", route: null })),
              );
            },
          }),
        ),
      ),
    );
    definirCsrf(CSRF_MOCK);
    const controle = new AbortController();
    const turno = await abrirTurno({
      pergunta: PERGUNTA,
      conversaId: ID_DEMO,
      turnoId: TURNO,
      signal: controle.signal,
    });
    const vistos: EventoChat[] = [];
    const leitura = (async () => {
      for await (const evento of turno.eventos) {
        vistos.push(evento);
        controle.abort();
      }
    })();
    await expect(leitura).rejects.toMatchObject({ name: "AbortError" });
    expect(vistos).toEqual([{ type: "status", stage: "roteando", route: null }]);
  });
});

describe("parar", () => {
  const QUADROS = [
    { type: "status", stage: "roteando", route: null },
    { type: "citations", citations: [] },
    { type: "verification", steps: [], confidence: 0.9, confidence_components: {} },
    { type: "token", text: "A resposta inteira." },
    {
      type: "done",
      result: {
        answer: "A resposta inteira.",
        claims: [],
        citations: [],
        tables: [],
        verification: [],
        confidence: 0.9,
        abstention_reason: null,
      },
    },
  ]
    .map(quadro)
    .join("");

  /** Lê o turno e aborta ao receber o primeiro evento. */
  async function pararNoPrimeiro(corpo: BodyInit) {
    servidor.use(http.post("*/v1/chat", () => sse(corpo)));
    definirCsrf(CSRF_MOCK);
    const controle = new AbortController();
    const turno = await abrirTurno({
      pergunta: PERGUNTA,
      conversaId: ID_DEMO,
      turnoId: TURNO,
      signal: controle.signal,
    });
    const vistos: string[] = [];
    const leitura = (async () => {
      for await (const evento of turno.eventos) {
        vistos.push(evento.type);
        controle.abort();
      }
    })();
    await expect(leitura).rejects.toMatchObject({ name: "AbortError" });
    return vistos;
  }

  it("não entrega os quadros que já tinham chegado na mesma escrita, com a conexão fechada", async () => {
    // A resposta inteira em uma escrita só: o abort cancela a rede, mas os bytes já estão lidos.
    expect(await pararNoPrimeiro(QUADROS)).toEqual(["status"]);
  });

  it("nem com a conexão ainda aberta", async () => {
    const aberta = new ReadableStream<Uint8Array>({
      start: (controle) => controle.enqueue(new TextEncoder().encode(QUADROS)),
    });
    expect(await pararNoPrimeiro(aberta)).toEqual(["status"]);
  });
});

/** O que a conversa guarda de um turno, lido pelo `GET /v1/conversas/{id}` do mock. */
async function mensagensDoTurno(conversaId: string, turnoId: string) {
  const conversa = await api<Conversa>(`/v1/conversas/${conversaId}`);
  return conversa.mensagens
    .filter((m) => m.turno_id === turnoId)
    .map((m) => (m.papel === "user" ? `user:${m.estado}:${m.erro_codigo}` : "assistant"));
}

describe("o mock do chat segue o contrato (PR #82)", () => {
  it("conversa nova entra na lista com o título provisório e, no done, com o definitivo", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: null, turnoId: TURNO });
    const titulos: string[] = [];
    for await (const evento of turno.eventos) {
      if (evento.type !== "title") continue;
      const lista = await api<PaginaConversas>("/v1/conversas?limite=1");
      titulos.push(
        `${evento.provisional}:${lista.itens[0]?.id === turno.conversaId}:${lista.itens[0]?.titulo_origem}`,
      );
    }
    expect(titulos).toEqual(["true:true:provisorio", "false:true:automatico"]);
    expect(await mensagensDoTurno(turno.conversaId, TURNO)).toEqual(["user:respondida:null", "assistant"]);
  });

  it("no segundo turno da conversa não há evento de título", async () => {
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO });
    expect((await todos(turno.eventos)).some((e) => e.type === "title")).toBe(false);
  });

  it("pergunta fora de escopo termina em done com abstenção, sem citações", async () => {
    definirCsrf(CSRF_MOCK);
    const pedido = { pergunta: "Quanto de imposto vou pagar?", conversaId: ID_DEMO, turnoId: TURNO };
    const fim = (await todos((await abrirTurno(pedido)).eventos)).at(-1);
    expect(fim).toMatchObject({ type: "done", result: { abstention_reason: "fora_de_escopo", claims: [] } });
  });

  it("llm_indisponivel: termina em error, e a pergunta fica guardada com o código", async () => {
    definirCsrf(CSRF_MOCK);
    const pedido = { pergunta: "Resuma a IN 2.255 #llm_indisponivel", conversaId: ID_DEMO, turnoId: TURNO };
    const eventos = await todos((await abrirTurno(pedido)).eventos);
    expect(eventos.at(-1)).toMatchObject({ type: "error", code: "llm_indisponivel" });
    expect(eventos.some((e) => e.type === "token")).toBe(false);
    expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual(["user:erro:llm_indisponivel"]);
  });

  it("resposta_nao_gravada: nunca vem done, e o reenvio com o mesmo turno_id responde", async () => {
    definirCsrf(CSRF_MOCK);
    const pedido = { pergunta: `${PERGUNTA} #resposta_nao_gravada`, conversaId: ID_DEMO, turnoId: TURNO };
    const primeira = await todos((await abrirTurno(pedido)).eventos);
    expect(primeira.at(-1)).toMatchObject({ type: "error", code: "resposta_nao_gravada" });
    expect(primeira.some((e) => e.type === "done")).toBe(false);
    expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual(["user:erro:resposta_nao_gravada"]);

    const segunda = await todos((await abrirTurno(pedido)).eventos);
    expect(segunda.at(-1)?.type).toBe("done");
    expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual(["user:respondida:null", "assistant"]);
  });

  it("conexão que fecha no meio: sem evento final, o turno fica interrompido e o reenvio responde", async () => {
    definirCsrf(CSRF_MOCK);
    const pedido = { pergunta: `${PERGUNTA} #queda`, conversaId: ID_DEMO, turnoId: TURNO };
    const primeira = await todos((await abrirTurno(pedido)).eventos);
    expect(primeira.map((e) => e.type)).toEqual(["status", "status", "status"]);
    expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual(["user:interrompida:null"]);

    const segunda = await todos((await abrirTurno(pedido)).eventos);
    expect(segunda.at(-1)?.type).toBe("done");
    expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual(["user:respondida:null", "assistant"]);
  });

  it("sair logo depois do título provisório interrompe o turno, e o reenvio roda de novo no lugar", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    definirCsrf(CSRF_MOCK);
    const controle = new AbortController();
    const turno = await abrirTurno({
      pergunta: PERGUNTA,
      conversaId: null,
      turnoId: TURNO,
      signal: controle.signal,
    });
    const vistos: string[] = [];
    const leitura = (async () => {
      for await (const evento of turno.eventos) {
        vistos.push(evento.type);
        controle.abort();
      }
    })();
    await expect(leitura).rejects.toMatchObject({ name: "AbortError" });
    expect(vistos).toEqual(["title"]);
    // Mais do que o roteiro inteiro levaria: o turno não segue sozinho depois que o cliente sai.
    await new Promise((resolver) => setTimeout(resolver, 400));
    expect(await mensagensDoTurno(turno.conversaId, TURNO)).toEqual(["user:interrompida:null"]);

    const reenvio = await abrirTurno({ pergunta: PERGUNTA, conversaId: turno.conversaId, turnoId: TURNO });
    const tipos = (await todos(reenvio.eventos)).map((e) => e.type);
    expect(tipos).toContain("status");
    expect(tipos.at(-1)).toBe("done");
    expect(await mensagensDoTurno(turno.conversaId, TURNO)).toEqual(["user:respondida:null", "assistant"]);
  });

  it("pedido cancelado que chega tarde ao handler: o turno fica interrompido, e o reenvio responde no lugar", async () => {
    // O cliente desiste com o pedido ainda a caminho, e o pedido chega à API depois. Dentro do
    // processo não há conexão que feche nem quem leia o stream: sem o mock olhar o sinal do
    // pedido, o turno ficaria pendente para sempre, e todo reenvio, em 409 turno_em_andamento.
    let naPorta = (): void => undefined;
    let soltar = (): void => undefined;
    const chegou = new Promise<void>((resolver) => (naPorta = resolver));
    const solta = new Promise<void>((resolver) => (soltar = resolver));
    servidor.use(
      http.post(
        "*/v1/chat",
        async () => {
          naPorta();
          await solta;
          return undefined; // segue para o handler do mock
        },
        { once: true },
      ),
    );
    definirCsrf(CSRF_MOCK);
    const pedido = { pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: TURNO };
    const controle = new AbortController();
    const primeiro = abrirTurno({ ...pedido, signal: controle.signal });
    await chegou;
    controle.abort();
    await expect(primeiro).rejects.toMatchObject({ name: "AbortError" });
    soltar();
    await vi.waitFor(async () =>
      expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual(["user:interrompida:null"]),
    );

    const eventos = await todos((await abrirTurno(pedido)).eventos);
    expect(eventos.at(-1)?.type).toBe("done");
    expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual(["user:respondida:null", "assistant"]);
  });

  it("sair no título definitivo não desfaz a resposta: ela já estava gravada, e o reenvio só reemite", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    definirCsrf(CSRF_MOCK);
    const controle = new AbortController();
    const turno = await abrirTurno({
      pergunta: PERGUNTA,
      conversaId: null,
      turnoId: TURNO,
      signal: controle.signal,
    });
    const leitura = (async () => {
      for await (const evento of turno.eventos) {
        if (evento.type !== "title" || evento.provisional) continue;
        // No instante do título definitivo, a API já gravou a resposta.
        expect(await mensagensDoTurno(turno.conversaId, TURNO)).toEqual([
          "user:respondida:null",
          "assistant",
        ]);
        controle.abort();
      }
    })();
    await expect(leitura).rejects.toMatchObject({ name: "AbortError" });
    await new Promise((resolver) => setTimeout(resolver, 100));
    expect(await mensagensDoTurno(turno.conversaId, TURNO)).toEqual(["user:respondida:null", "assistant"]);

    const reenvio = await abrirTurno({ pergunta: PERGUNTA, conversaId: turno.conversaId, turnoId: TURNO });
    expect((await todos(reenvio.eventos)).map((e) => e.type)).toEqual([
      "citations",
      "verification",
      "token",
      "done",
    ]);
  });

  it("o CPF sai da pergunta antes de ela ser comparada, guardada ou virar título", async () => {
    definirCsrf(CSRF_MOCK);
    const pergunta = `Pendências do CPF ${CPF}?`;
    const turno = await abrirTurno({ pergunta, conversaId: null, turnoId: TURNO });
    const eventos = await todos(turno.eventos);
    const titulos = eventos.flatMap((e) => (e.type === "title" ? [e.title] : []));
    const lista = await api<PaginaConversas>("/v1/conversas?limite=1");
    const conversa = await api<Conversa>(`/v1/conversas/${turno.conversaId}`);

    expect(titulos).toHaveLength(2);
    expect(lista.itens[0]?.id).toBe(turno.conversaId);
    // As três saídas: os eventos de título, a lista e o histórico.
    const saidas = JSON.stringify([titulos, lista, conversa]);
    expect(saidas).not.toContain(CPF);
    expect(saidas).not.toContain(SO_DIGITOS);
    expect(conversa.mensagens[0]?.conteudo).toMatch(/^Pendências do CPF <cpf:[0-9a-f]{64}>\?$/);

    // O mesmo CPF só com dígitos é a mesma pergunta: o reenvio reemite, sem divergir nem duplicar.
    const reenvio = await abrirTurno({
      pergunta: `Pendências do CPF ${SO_DIGITOS}?`,
      conversaId: turno.conversaId,
      turnoId: TURNO,
    });
    expect((await todos(reenvio.eventos)).map((e) => e.type)).toEqual([
      "citations",
      "verification",
      "token",
      "done",
    ]);
    const depois = await api<Conversa>(`/v1/conversas/${turno.conversaId}`);
    expect(depois.mensagens.map((m) => m.papel)).toEqual(["user", "assistant"]);
    expect(JSON.stringify(depois)).not.toContain(SO_DIGITOS);
  });

  it("um algarismo de outra escrita não deixa o CPF passar em claro, e o reenvio em ASCII reemite", async () => {
    definirCsrf(CSRF_MOCK);
    // Só o primeiro algarismo em arábico-índico (U+0665 é o 5). A API dá o mesmo token nas duas grafias.
    const misto = `\u0665${CPF.slice(1)}`;
    const turno = await abrirTurno({
      pergunta: `Pendências do CPF ${misto}?`,
      conversaId: null,
      turnoId: TURNO,
    });
    const eventos = await todos(turno.eventos);
    const titulos = eventos.flatMap((e) => (e.type === "title" ? [e.title] : []));
    const lista = await api<PaginaConversas>("/v1/conversas?limite=1");
    const conversa = await api<Conversa>(`/v1/conversas/${turno.conversaId}`);

    expect(titulos).toHaveLength(2);
    expect(lista.itens[0]?.id).toBe(turno.conversaId);
    const saidas = JSON.stringify([titulos, lista, conversa]);
    for (const resto of [misto, CPF.slice(1), SO_DIGITOS.slice(1), "\u0665"])
      expect(saidas).not.toContain(resto);
    const guardada = conversa.mensagens[0]?.conteudo ?? "";
    expect(guardada).toMatch(/^Pendências do CPF <cpf:[0-9a-f]{64}>\?$/);

    // A mesma pergunta com o CPF em ASCII é o mesmo turno: reemite, sem 409 e sem duplicar.
    const reenvio = await abrirTurno({
      pergunta: `Pendências do CPF ${CPF}?`,
      conversaId: turno.conversaId,
      turnoId: TURNO,
    });
    expect((await todos(reenvio.eventos)).map((e) => e.type)).toEqual([
      "citations",
      "verification",
      "token",
      "done",
    ]);
    const depois = await api<Conversa>(`/v1/conversas/${turno.conversaId}`);
    expect(depois.mensagens.map((m) => m.papel)).toEqual(["user", "assistant"]);
    expect(depois.mensagens[0]?.conteudo).toBe(guardada);

    // E o mesmo token sai em outra conversa, com a grafia ASCII.
    const outra = await abrirTurno({
      pergunta: `Pendências do CPF ${CPF}?`,
      conversaId: null,
      turnoId: TURNO,
    });
    await todos(outra.eventos);
    expect((await api<Conversa>(`/v1/conversas/${outra.conversaId}`)).mensagens[0]?.conteudo).toBe(guardada);
  });

  it("número com cara de CPF e dígito verificador errado fica como veio", async () => {
    definirCsrf(CSRF_MOCK);
    const turno = await abrirTurno({
      pergunta: "Protocolo 529.982.247-26?",
      conversaId: null,
      turnoId: TURNO,
    });
    await todos(turno.eventos);
    const conversa = await api<Conversa>(`/v1/conversas/${turno.conversaId}`);
    expect(conversa.mensagens[0]?.conteudo).toBe("Protocolo 529.982.247-26?");
  });

  it("o turno de uma conversa de exemplo, lido no GET, é reemitido sem mudar a conversa", async () => {
    definirCsrf(CSRF_MOCK);
    const antes = await api<Conversa>(`/v1/conversas/${ID_DEMO}`);
    const primeira = antes.mensagens.find((m) => m.papel === "user");
    if (!primeira) throw new Error("a conversa de exemplo não tem pergunta");

    const turno = await abrirTurno({
      pergunta: primeira.conteudo,
      conversaId: ID_DEMO,
      turnoId: primeira.turno_id,
    });
    expect((await todos(turno.eventos)).map((e) => e.type)).toEqual([
      "citations",
      "verification",
      "token",
      "done",
    ]);
    expect((await api<Conversa>(`/v1/conversas/${ID_DEMO}`)).mensagens).toEqual(antes.mensagens);
  });

  it("outra pergunta com o turno_id de uma conversa de exemplo dá 409 turno_divergente", async () => {
    definirCsrf(CSRF_MOCK);
    const antes = await api<Conversa>(`/v1/conversas/${ID_DEMO}`);
    const turnoId = antes.mensagens[0]?.turno_id ?? "";
    await expect(
      abrirTurno({ pergunta: "Outra pergunta?", conversaId: ID_DEMO, turnoId }),
    ).rejects.toMatchObject({ status: 409, codigo: "turno_divergente" });
    expect((await api<Conversa>(`/v1/conversas/${ID_DEMO}`)).mensagens).toEqual(antes.mensagens);
  });

  it("recusa campo desconhecido e id com cara de documento, como a API", async () => {
    definirCsrf(CSRF_MOCK);
    const enviar = (corpo: unknown) =>
      fetch("/api/v1/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_MOCK },
        body: JSON.stringify(corpo),
      }).then((r) => r.status);
    expect(await enviar({ question: PERGUNTA, extra: 1 })).toBe(422);
    expect(await enviar({ question: "   " })).toBe(422);
    expect(await enviar({ question: "a".repeat(2001) })).toBe(422);
    // O teto conta caracteres: 2.000 símbolos fora do plano básico ainda cabem.
    expect(await enviar({ question: "\u{1d7d3}".repeat(2000) })).toBe(200);
    expect(await enviar({ question: PERGUNTA, turno_id: "a1b2c3d401234567890123abcdefabcd" })).toBe(422);
    expect(await enviar({ question: PERGUNTA, conversation_id: "curto" })).toBe(422);
    expect(await enviar({ question: PERGUNTA })).toBe(200);
  });
});

describe("o stream do mock e o sinal do pedido", () => {
  const eventos = [{ type: "status", stage: "routing" }, { type: "done" }];
  const comSinal = (sinal: AbortSignal) => {
    const aoInterromper = vi.fn();
    const stream = transmitir(eventos, {
      intervaloMs: 0,
      antesDeEmitir: () => true,
      aoInterromper,
      sinal,
    });
    return { stream, aoInterromper };
  };

  it("sinal já abortado: a interrupção é avisada sem ninguém ler o stream", () => {
    const { aoInterromper } = comSinal(AbortSignal.abort());
    expect(aoInterromper).toHaveBeenCalledOnce();
  });

  it("sinal abortado depois, ainda sem leitor: a interrupção é avisada uma vez só", async () => {
    const controle = new AbortController();
    const { stream, aoInterromper } = comSinal(controle.signal);
    expect(aoInterromper).not.toHaveBeenCalled();
    controle.abort();
    expect(aoInterromper).toHaveBeenCalledOnce();
    // O cancelamento do stream, que também avisa, não repete o aviso.
    await stream.cancel();
    expect(aoInterromper).toHaveBeenCalledOnce();
  });

  it("depois do evento final, o sinal não muda mais nada", async () => {
    const controle = new AbortController();
    const { stream, aoInterromper } = comSinal(controle.signal);
    const leitor = stream.getReader();
    while (!(await leitor.read()).done);
    controle.abort();
    expect(aoInterromper).not.toHaveBeenCalled();
  });
});

describe("o mock do chat: conversa com o id gerado pelo cliente (#141)", () => {
  const NOVA = OUTRA_CONVERSA;
  const OUTRO_TURNO = TURNO.replace("0a", "0b");
  const pedido = { pergunta: PERGUNTA, conversaId: NOVA, novaConversa: true, turnoId: TURNO };
  const total = async () => (await api<PaginaConversas>("/v1/conversas?limite=100")).itens.length;

  it("cria a conversa com o id recebido, como primeiro turno, e devolve os mesmos ids", async () => {
    definirCsrf(CSRF_MOCK);
    const antes = await total();
    const turno = await abrirTurno(pedido);
    expect(turno.conversaId).toBe(NOVA);
    const eventos = await todos(turno.eventos);
    expect(eventos.at(-1)?.type).toBe("done");
    expect(eventos.filter((e) => e.type === "title")).toHaveLength(2);
    expect(await mensagensDoTurno(NOVA, TURNO)).toEqual(["user:respondida:null", "assistant"]);
    expect((await api<PaginaConversas>("/v1/conversas?limite=1")).itens[0]?.id).toBe(NOVA);
    expect(await total()).toBe(antes + 1);
  });

  it("o reenvio da primeira pergunta cai na mesma conversa: reemite a resposta, sem criar outra", async () => {
    definirCsrf(CSRF_MOCK);
    const antes = await total();
    const primeira = await todos((await abrirTurno(pedido)).eventos);
    const segunda = await todos((await abrirTurno(pedido)).eventos);
    expect(segunda.map((e) => e.type)).toEqual(["citations", "verification", "token", "done"]);
    expect(segunda.at(-1)).toEqual(primeira.at(-1));
    expect(await total()).toBe(antes + 1);
    expect(await mensagensDoTurno(NOVA, TURNO)).toEqual(["user:respondida:null", "assistant"]);
  });

  it("o reenvio da primeira pergunta que ficou interrompida responde de novo, no mesmo lugar", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    definirCsrf(CSRF_MOCK);
    const controle = new AbortController();
    const primeiro = await abrirTurno({ ...pedido, signal: controle.signal });
    controle.abort();
    await expect(todos(primeiro.eventos)).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(async () =>
      expect(await mensagensDoTurno(NOVA, TURNO)).toEqual(["user:interrompida:null"]),
    );

    const eventos = await todos((await abrirTurno(pedido)).eventos);
    expect(eventos.at(-1)?.type).toBe("done");
    expect(await mensagensDoTurno(NOVA, TURNO)).toEqual(["user:respondida:null", "assistant"]);
  });

  it("pedido que chega depois de o cliente desistir: o turno fica interrompido, e o reenvio responde no lugar", async () => {
    // Dentro do processo não há conexão que feche: sem o mock olhar o sinal do pedido, ninguém
    // leria nem cancelaria o stream, e o turno ficaria pendente para sempre.
    let naPorta = (): void => undefined;
    let soltar = (): void => undefined;
    const chegou = new Promise<void>((resolver) => (naPorta = resolver));
    const solta = new Promise<void>((resolver) => (soltar = resolver));
    servidor.use(
      http.post(
        "*/v1/chat",
        async () => {
          naPorta();
          await solta;
          return undefined; // segue para o handler do mock
        },
        { once: true },
      ),
    );
    definirCsrf(CSRF_MOCK);
    const antes = await total();
    const controle = new AbortController();
    const primeiro = abrirTurno({ ...pedido, signal: controle.signal });
    await chegou;
    controle.abort();
    await expect(primeiro).rejects.toMatchObject({ name: "AbortError" });
    soltar();
    await vi.waitFor(async () =>
      expect(await mensagensDoTurno(NOVA, TURNO)).toEqual(["user:interrompida:null"]),
    );

    const eventos = await todos((await abrirTurno(pedido)).eventos);
    expect(eventos.at(-1)?.type).toBe("done");
    expect(await mensagensDoTurno(NOVA, TURNO)).toEqual(["user:respondida:null", "assistant"]);
    expect(await total()).toBe(antes + 1);
  });

  it("id que já existe com outro turno inicial dá 409 conversa_existente, e nada é gravado", async () => {
    definirCsrf(CSRF_MOCK);
    await todos((await abrirTurno(pedido)).eventos);
    await expect(abrirTurno({ ...pedido, turnoId: OUTRO_TURNO })).rejects.toMatchObject({
      status: 409,
      codigo: "conversa_existente",
    });
    // Uma conversa que já existia antes também: o turno inicial dela é outro.
    await expect(abrirTurno({ ...pedido, conversaId: ID_DEMO })).rejects.toMatchObject({
      status: 409,
      codigo: "conversa_existente",
    });
    expect(await mensagensDoTurno(NOVA, OUTRO_TURNO)).toEqual([]);
    expect(await mensagensDoTurno(ID_DEMO, TURNO)).toEqual([]);
  });

  it("o turno inicial retomado depois de outra pergunta continua sendo o inicial", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    definirCsrf(CSRF_MOCK);
    const antes = await total();
    // A primeira pergunta cria a conversa e fica interrompida.
    const controle = new AbortController();
    const primeiro = await abrirTurno({ ...pedido, signal: controle.signal });
    controle.abort();
    await expect(todos(primeiro.eventos)).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(async () =>
      expect(await mensagensDoTurno(NOVA, TURNO)).toEqual(["user:interrompida:null"]),
    );
    // Outra aba pergunta na mesma conversa e é respondida. Depois a primeira é retomada.
    const outra = { pergunta: "Quais tipos de passivo existem?", conversaId: NOVA, turnoId: OUTRO_TURNO };
    expect((await todos((await abrirTurno(outra)).eventos)).at(-1)?.type).toBe("done");
    expect((await todos((await abrirTurno(pedido)).eventos)).at(-1)?.type).toBe("done");

    // Como na API, a conversa sai por turno, na ordem das perguntas: a resposta da primeira nasceu por
    // último, e vem logo depois dela.
    const { mensagens } = await api<Conversa>(`/v1/conversas/${NOVA}`);
    expect(mensagens.map((m) => `${m.papel}:${m.turno_id === TURNO ? "primeira" : "outra"}`)).toEqual([
      "user:primeira",
      "assistant:primeira",
      "user:outra",
      "assistant:outra",
    ]);
    const [pergunta, resposta, outraPergunta, outraResposta] = mensagens.map((m) => m.id);
    expect([pergunta, outraPergunta, outraResposta, resposta]).toEqual(
      mensagens.map((m) => m.id).sort((a, b) => a - b),
    );

    // A primeira pergunta segue sendo o turno inicial: o reenvio dela reemite, na mesma conversa.
    const reenvio = await abrirTurno(pedido);
    expect(reenvio.conversaId).toBe(NOVA);
    expect((await todos(reenvio.eventos)).map((e) => e.type)).toEqual([
      "citations",
      "verification",
      "token",
      "done",
    ]);
    // A outra pergunta nunca foi o turno inicial.
    await expect(abrirTurno({ ...outra, novaConversa: true })).rejects.toMatchObject({
      status: 409,
      codigo: "conversa_existente",
    });
    expect(await total()).toBe(antes + 1);
  });

  it("a pergunta nova em uma conversa de exemplo entra depois das que já estavam nela", async () => {
    definirCsrf(CSRF_MOCK);
    const antes = (await api<Conversa>(`/v1/conversas/${ID_DEMO}`)).mensagens.map((m) => m.id);
    await todos(
      (await abrirTurno({ pergunta: PERGUNTA, conversaId: ID_DEMO, turnoId: OUTRO_TURNO })).eventos,
    );
    const depois = (await api<Conversa>(`/v1/conversas/${ID_DEMO}`)).mensagens;
    expect(depois.map((m) => m.id).slice(0, antes.length)).toEqual(antes);
    expect(depois.slice(antes.length).map((m) => m.turno_id)).toEqual([OUTRO_TURNO, OUTRO_TURNO]);
  });

  it("o mesmo turno inicial com outra pergunta dá 409 turno_divergente", async () => {
    definirCsrf(CSRF_MOCK);
    await todos((await abrirTurno(pedido)).eventos);
    await expect(abrirTurno({ ...pedido, pergunta: "Outra pergunta" })).rejects.toMatchObject({
      status: 409,
      codigo: "turno_divergente",
    });
  });

  it("nova_conversa exige os dois ids; sem ela, um id desconhecido continua dando 404", async () => {
    definirCsrf(CSRF_MOCK);
    const enviar = (corpo: unknown) =>
      fetch("/api/v1/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_MOCK },
        body: JSON.stringify(corpo),
      }).then((r) => r.status);
    const ids = { conversation_id: NOVA, turno_id: TURNO };
    expect(await enviar({ question: PERGUNTA, nova_conversa: true })).toBe(422);
    expect(await enviar({ question: PERGUNTA, nova_conversa: true, conversation_id: NOVA })).toBe(422);
    expect(await enviar({ question: PERGUNTA, nova_conversa: true, turno_id: TURNO })).toBe(422);
    expect(await enviar({ question: PERGUNTA, nova_conversa: "sim", ...ids })).toBe(422);
    expect(await enviar({ question: PERGUNTA, nova_conversa: null, ...ids })).toBe(422);
    // Texto com espaço em volta não é booleano para a API.
    expect(await enviar({ question: PERGUNTA, nova_conversa: " true ", ...ids })).toBe(422);
    expect(await enviar({ question: PERGUNTA, nova_conversa: "TRUE ", ...ids })).toBe(422);
    // O booleano é lido como na API: "false" e 0 valem como falso, e o id desconhecido dá 404.
    expect(await enviar({ question: PERGUNTA, nova_conversa: "false", ...ids })).toBe(404);
    expect(await enviar({ question: PERGUNTA, nova_conversa: 0, ...ids })).toBe(404);
    expect(await enviar({ question: PERGUNTA, ...ids })).toBe(404);
    expect(await enviar({ question: PERGUNTA, nova_conversa: false, ...ids })).toBe(404);
    expect(await enviar({ question: PERGUNTA, nova_conversa: true, ...ids })).toBe(200);
  });
});
