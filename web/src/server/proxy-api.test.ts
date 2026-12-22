// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITE_DO_CORPO, repassar } from "./proxy-api";
import { esquecerCadeiasVistas } from "./sessao";

const API = "http://api.interna:8000";

function pedido(caminho: string, init: RequestInit = {}): Request {
  return new Request(`https://web.exemplo${caminho}`, init);
}

/** `fetch` falso que guarda o que recebeu e devolve a resposta dada. */
function apiFalsa(resposta: Response = Response.json({ ok: true })) {
  const buscar = vi.fn<typeof fetch>(async () => resposta);
  const recebido = () => {
    const [url, init] = buscar.mock.calls[0]!;
    return { url: String(url), init: init!, headers: new Headers(init!.headers) };
  };
  return { buscar, recebido };
}

beforeEach(() => {
  esquecerCadeiasVistas();
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

describe("repassar", () => {
  it("repassa caminho, query, método, corpo e só os headers permitidos", async () => {
    const { buscar, recebido } = apiFalsa();
    await repassar(
      pedido("/api/v1/conversas?arquivadas=true&limite=30", {
        method: "POST",
        body: JSON.stringify({ titulo: "x" }),
        headers: {
          "content-type": "application/json",
          cookie: "tema=escuro; irpf_sessao=abc; rastreio=xyz",
          "x-csrf-token": "tok",
          origin: "https://web.exemplo",
          authorization: "Bearer segredo",
          host: "web.exemplo",
          "x-forwarded-host": "outro",
        },
      }),
      ["v1", "conversas"],
      { apiUrl: API, fetch: buscar },
    );

    const { url, init, headers } = recebido();
    expect(url).toBe(`${API}/v1/conversas?arquivadas=true&limite=30`);
    expect(init.method).toBe("POST");
    expect(new TextDecoder().decode(init.body as Uint8Array)).toBe('{"titulo":"x"}');
    expect(init.redirect).toBe("manual");
    expect(Object.fromEntries(headers)).toEqual({
      "content-type": "application/json",
      cookie: "irpf_sessao=abc",
      origin: "https://web.exemplo",
      "x-csrf-token": "tok",
    });
  });

  it("sem cookie de sessão, não manda header de cookie nenhum para a API", async () => {
    const { buscar, recebido } = apiFalsa();
    await repassar(
      pedido("/api/v1/sessao", { headers: { cookie: "tema=escuro; rastreio=xyz" } }),
      ["v1", "sessao"],
      {
        apiUrl: API,
        fetch: buscar,
      },
    );
    expect(recebido().headers.has("cookie")).toBe(false);
  });

  it.each([
    [2, "1.2.3.4, 198.51.100.4, 203.0.113.7", "198.51.100.4"],
    [3, "1.2.3.4, 198.51.100.4, 203.0.113.7", "1.2.3.4"],
    // Cadeia mais curta que o número de saltos: não há IP confiável, então não manda nenhum.
    [2, "203.0.113.7", null],
  ])(
    "com %i saltos confiáveis e a cadeia %j, o IP do cliente é %j",
    async (saltosConfiaveis, cadeia, esperado) => {
      const { buscar, recebido } = apiFalsa();
      await repassar(pedido("/api/v1/sessao", { headers: { "x-forwarded-for": cadeia } }), ["v1", "sessao"], {
        apiUrl: API,
        fetch: buscar,
        saltosConfiaveis,
      });
      expect(recebido().headers.get("x-forwarded-for")).toBe(esperado);
    },
  );

  it("avisa no log, sem IP, quando a cadeia não tem o tamanho configurado; uma vez por tamanho", async () => {
    const { buscar } = apiFalsa();
    const pedir = (cadeia: string) =>
      repassar(pedido("/api/v1/sessao", { headers: { "x-forwarded-for": cadeia } }), ["v1", "sessao"], {
        apiUrl: API,
        fetch: buscar,
      });

    await pedir("203.0.113.7");
    expect(console.warn).not.toHaveBeenCalled();

    await pedir("198.51.100.4, 203.0.113.7");
    await pedir("198.51.100.9, 203.0.113.8");
    expect(console.warn).toHaveBeenCalledExactlyOnceWith(
      "proxy_api: X-Forwarded-For chegou com 2 valores e TRUSTED_PROXY_HOPS é 1",
    );
  });

  it("manda no X-Forwarded-For só o IP que a borda acrescentou", async () => {
    const { buscar, recebido } = apiFalsa();
    await repassar(
      pedido("/api/v1/sessao", { headers: { "x-forwarded-for": "1.2.3.4, 10.0.0.9 , 203.0.113.7" } }),
      ["v1", "sessao"],
      { apiUrl: API, fetch: buscar },
    );
    expect(recebido().headers.get("x-forwarded-for")).toBe("203.0.113.7");
  });

  it.each([
    [["v1", "ingestao"]],
    [["docs"]],
    [["openapi.json"]],
    [["v1", "conversas", ".."]],
    [["v1", "conversas", "a/b"]],
    [["v1", "conversasx"]],
    [[]],
  ])("responde 404 sem chamar a API para %j", async (segmentos) => {
    const { buscar } = apiFalsa();
    const resposta = await repassar(pedido("/api/x"), segmentos, { apiUrl: API, fetch: buscar });
    expect(resposta.status).toBe(404);
    expect(buscar).not.toHaveBeenCalled();
  });

  it("recusa método fora da lista", async () => {
    const { buscar } = apiFalsa();
    const resposta = await repassar(
      pedido("/api/v1/sessao", { method: "PUT", body: "{}" }),
      ["v1", "sessao"],
      {
        apiUrl: API,
        fetch: buscar,
      },
    );
    expect(resposta.status).toBe(405);
    expect(buscar).not.toHaveBeenCalled();
  });

  it("recusa corpo acima do limite", async () => {
    const { buscar } = apiFalsa();
    const resposta = await repassar(
      pedido("/api/v1/chat", { method: "POST", body: "a".repeat(LIMITE_DO_CORPO + 1) }),
      ["v1", "chat"],
      { apiUrl: API, fetch: buscar },
    );
    expect(resposta.status).toBe(413);
    expect(buscar).not.toHaveBeenCalled();
  });

  it("para de ler o corpo assim que ele passa do limite, mesmo sem Content-Length", async () => {
    const pedaco = new Uint8Array(16 * 1024);
    let lidos = 0;
    let cancelado = false;
    const corpo = new ReadableStream<Uint8Array>({
      pull(controle) {
        lidos += 1;
        if (lidos > 1000) controle.close();
        else controle.enqueue(pedaco);
      },
      cancel() {
        cancelado = true;
      },
    });
    const { buscar } = apiFalsa();
    const resposta = await repassar(
      pedido("/api/v1/chat", { method: "POST", body: corpo, duplex: "half" } as RequestInit),
      ["v1", "chat"],
      { apiUrl: API, fetch: buscar },
    );

    expect(resposta.status).toBe(413);
    expect(buscar).not.toHaveBeenCalled();
    expect(cancelado).toBe(true);
    // 64 KiB em pedaços de 16 KiB: lê cinco, no máximo mais um ou dois que o stream adianta.
    expect(lidos).toBeLessThan(10);
  });

  it("devolve status, corpo, o cookie de sessão e só os headers permitidos da API", async () => {
    const headers = new Headers({
      "content-type": "application/json",
      "x-conversation-id": "a".repeat(32),
      "x-turno-id": "b".repeat(32),
      "x-request-id": "req-1",
      "retry-after": "30",
      server: "uvicorn",
      "x-custo-usd": "0.01",
    });
    headers.append("set-cookie", "irpf_sessao=abc; HttpOnly; Secure; SameSite=Lax; Path=/");
    headers.append("set-cookie", "outro=1; Path=/");
    const { buscar } = apiFalsa(new Response('{"erro":1}', { status: 429, headers }));

    const resposta = await repassar(
      pedido("/api/v1/sessao", { method: "POST", body: "{}" }),
      ["v1", "sessao"],
      {
        apiUrl: API,
        fetch: buscar,
      },
    );

    expect(resposta.status).toBe(429);
    expect(await resposta.text()).toBe('{"erro":1}');
    // Só o cookie de sessão volta ao navegador: outro cookie que a API venha a emitir não passa.
    expect(resposta.headers.getSetCookie()).toEqual([
      "irpf_sessao=abc; HttpOnly; Secure; SameSite=Lax; Path=/",
    ]);
    expect(resposta.headers.get("x-conversation-id")).toBe("a".repeat(32));
    expect(resposta.headers.get("x-turno-id")).toBe("b".repeat(32));
    expect(resposta.headers.get("retry-after")).toBe("30");
    expect(resposta.headers.get("server")).toBeNull();
    expect(resposta.headers.get("x-custo-usd")).toBeNull();
  });

  it("responde no-store quando a API não diz como guardar, e respeita o que ela disser", async () => {
    const semCabecalho = apiFalsa(Response.json({ usuario: "consultor", csrf_token: "tok" }));
    const sessao = await repassar(pedido("/api/v1/sessao"), ["v1", "sessao"], {
      apiUrl: API,
      fetch: semCabecalho.buscar,
    });
    expect(sessao.headers.get("cache-control")).toBe("no-store");

    const sse = apiFalsa(
      new Response("data: {}\n\n", {
        headers: { "content-type": "text/event-stream", "cache-control": "no-cache, no-transform" },
      }),
    );
    const chat = await repassar(pedido("/api/v1/chat", { method: "POST", body: "{}" }), ["v1", "chat"], {
      apiUrl: API,
      fetch: sse.buscar,
    });
    expect(chat.headers.get("cache-control")).toBe("no-cache, no-transform");
  });

  it("as respostas de erro do próprio repasse também são no-store", async () => {
    const { buscar } = apiFalsa();
    const naoEncontrada = await repassar(pedido("/api/docs"), ["docs"], { apiUrl: API, fetch: buscar });
    const semApi = await repassar(pedido("/api/v1/sessao"), ["v1", "sessao"], { apiUrl: undefined });
    expect(naoEncontrada.headers.get("cache-control")).toBe("no-store");
    expect(semApi.headers.get("cache-control")).toBe("no-store");
  });

  it("repassa o SSE em stream, evento a evento", async () => {
    let liberarSegundo!: () => void;
    const corpo = new ReadableStream<Uint8Array>({
      async start(controle) {
        controle.enqueue(new TextEncoder().encode('data: {"type":"status"}\n\n'));
        await new Promise<void>((resolver) => (liberarSegundo = resolver));
        controle.enqueue(new TextEncoder().encode('data: {"type":"done"}\n\n'));
        controle.close();
      },
    });
    const { buscar } = apiFalsa(new Response(corpo, { headers: { "content-type": "text/event-stream" } }));

    const resposta = await repassar(pedido("/api/v1/chat", { method: "POST", body: "{}" }), ["v1", "chat"], {
      apiUrl: API,
      fetch: buscar,
    });
    const leitor = resposta.body!.getReader();

    // O primeiro evento chega antes de a API mandar o segundo: nada fica retido.
    const primeiro = await leitor.read();
    expect(new TextDecoder().decode(primeiro.value)).toContain('"status"');
    liberarSegundo();
    const segundo = await leitor.read();
    expect(new TextDecoder().decode(segundo.value)).toContain('"done"');
    expect(resposta.headers.get("content-type")).toBe("text/event-stream");
  });

  it("responde 502 sem detalhes quando a API não responde", async () => {
    const silencio = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const buscar = vi.fn<typeof fetch>(async () => {
      throw new Error("connect ECONNREFUSED api.interna:8000");
    });
    const resposta = await repassar(pedido("/api/v1/sessao"), ["v1", "sessao"], {
      apiUrl: API,
      fetch: buscar,
    });

    expect(resposta.status).toBe(502);
    const texto = await resposta.text();
    expect(JSON.parse(texto).error.code).toBe("api_indisponivel");
    expect(texto).not.toContain("api.interna");
    expect(JSON.stringify(silencio.mock.calls)).not.toContain("api.interna");
  });

  it("responde 502 quando API_INTERNAL_URL não está definida", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { buscar } = apiFalsa();
    const resposta = await repassar(pedido("/api/v1/sessao"), ["v1", "sessao"], {
      apiUrl: undefined,
      fetch: buscar,
    });
    expect(resposta.status).toBe(502);
    expect(buscar).not.toHaveBeenCalled();
  });

  it("cancela a chamada à API quando o cliente desconecta", async () => {
    const controle = new AbortController();
    const buscar = vi.fn<typeof fetch>(
      (_url, init) =>
        new Promise((_, rejeitar) => {
          init!.signal!.addEventListener("abort", () => rejeitar(new DOMException("abortado", "AbortError")));
        }),
    );
    const pendente = repassar(
      pedido("/api/v1/chat", { method: "POST", body: "{}", signal: controle.signal }),
      ["v1", "chat"],
      { apiUrl: API, fetch: buscar },
    );
    await vi.waitFor(() => expect(buscar).toHaveBeenCalled());
    controle.abort();
    expect((await pendente).status).toBe(499);
  });
});
