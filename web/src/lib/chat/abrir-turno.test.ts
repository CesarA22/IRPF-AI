import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { quadro } from "../../../mocks/chat.ts";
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
    expect(JSON.stringify(eventos)).not.toMatch(/cypher|cost_usd|prompt_versions/);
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

    servidor.use(http.post("*/v1/chat", () => sse("", { "X-Turno-ID": TURNO.replace("0a", "0c") })));
    await expect(abrirTurno(pedido)).rejects.toMatchObject(invalida);

    servidor.use(http.post("*/v1/chat", () => sse("", { "X-Conversation-ID": OUTRA_CONVERSA })));
    await expect(abrirTurno(pedido)).rejects.toMatchObject(invalida);

    servidor.use(http.post("*/v1/chat", () => sse("", { "X-Conversation-ID": "nao-e-um-id" })));
    await expect(abrirTurno({ ...pedido, conversaId: null })).rejects.toBeInstanceOf(ErroApi);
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
    expect(await enviar({ question: PERGUNTA, turno_id: "a1b2c3d401234567890123abcdefabcd" })).toBe(422);
    expect(await enviar({ question: PERGUNTA, conversation_id: "curto" })).toBe(422);
    expect(await enviar({ question: PERGUNTA })).toBe(200);
  });
});
