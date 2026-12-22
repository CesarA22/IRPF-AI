// @vitest-environment node
import { describe, expect, it, vi } from "vitest";
import { lerConversa } from "./conversa";

const API = "http://api.interna:8000";
const ID = "a1f0c3d2e4b5a6978877f6e5d4c3b2a1";
const CONVERSA = { id: ID, titulo: "Tipos de ativo por contribuinte", mensagens: [] };

const pedido = (headers: Record<string, string> = { cookie: "irpf_sessao=abc" }) => new Headers(headers);

function apiFalsa(resposta: Response = Response.json(CONVERSA)) {
  const buscar = vi.fn<typeof fetch>(async () => resposta);
  const recebido = () => {
    const [url, init] = buscar.mock.calls[0]!;
    return { url: String(url), init: init!, headers: Object.fromEntries(new Headers(init!.headers)) };
  };
  return { buscar, recebido };
}

describe("lerConversa", () => {
  it("busca a conversa com a sessão de quem pediu, e só com ela", async () => {
    const { buscar, recebido } = apiFalsa();
    const resultado = await lerConversa(ID, {
      apiUrl: API,
      pedido: pedido({
        cookie: "tema=escuro; irpf_sessao=abc; rastreio=xyz",
        "x-real-ip": "203.0.113.7",
        "x-forwarded-for": "1.2.3.4, 9.9.9.9",
        authorization: "Bearer segredo",
      }),
      fetch: buscar,
    });

    expect(resultado).toEqual(CONVERSA);
    const { url, init, headers } = recebido();
    expect(url).toBe(`${API}/v1/conversas/${ID}`);
    expect(headers).toEqual({
      accept: "application/json",
      cookie: "irpf_sessao=abc",
      "x-forwarded-for": "203.0.113.7",
      "x-real-ip": "203.0.113.7",
    });
    expect(init.cache).toBe("no-store");
    expect(init.redirect).toBe("manual");
  });

  it("sem X-Real-IP, não manda IP nenhum, mesmo que venha um X-Forwarded-For", async () => {
    const { buscar, recebido } = apiFalsa();
    await lerConversa(ID, {
      apiUrl: API,
      pedido: pedido({ cookie: "irpf_sessao=abc", "x-forwarded-for": "1.2.3.4" }),
      fetch: buscar,
    });
    expect(recebido().headers).toEqual({ accept: "application/json", cookie: "irpf_sessao=abc" });
  });

  it("sem cookie de sessão, nem chama a API", async () => {
    const { buscar } = apiFalsa();
    expect(await lerConversa(ID, { apiUrl: API, pedido: pedido({}), fetch: buscar })).toBe("sem_sessao");
    expect(buscar).not.toHaveBeenCalled();
  });

  it("sessão que a API não aceita mais vira sem_sessao", async () => {
    const { buscar } = apiFalsa(Response.json({ error: { code: "sessao_necessaria" } }, { status: 401 }));
    expect(await lerConversa(ID, { apiUrl: API, pedido: pedido(), fetch: buscar })).toBe("sem_sessao");
  });

  it.each(["../sessao", "a1f0", "A1F0C3D2E4B5A6978877F6E5D4C3B2A1", `${ID}/compartilhar`, ""])(
    "não chama a API com id fora do formato (%j)",
    async (id) => {
      const { buscar } = apiFalsa();
      expect(await lerConversa(id, { apiUrl: API, pedido: pedido(), fetch: buscar })).toBeNull();
      expect(buscar).not.toHaveBeenCalled();
    },
  );

  it.each([404, 500, 502])("resposta %i deixa a tela buscar e mostrar o estado certo", async (status) => {
    const { buscar } = apiFalsa(Response.json({ error: { code: "x" } }, { status }));
    expect(await lerConversa(ID, { apiUrl: API, pedido: pedido(), fetch: buscar })).toBeNull();
  });

  it("falha de rede ou prazo não derruba a página", async () => {
    const buscar = vi.fn<typeof fetch>(async () => {
      throw new Error("connect ECONNREFUSED");
    });
    expect(await lerConversa(ID, { apiUrl: API, pedido: pedido(), fetch: buscar })).toBeNull();
  });

  it("sem API_INTERNAL_URL, deixa a busca para o navegador", async () => {
    const { buscar } = apiFalsa();
    expect(await lerConversa(ID, { apiUrl: undefined, pedido: pedido(), fetch: buscar })).toBeNull();
    expect(buscar).not.toHaveBeenCalled();
  });
});
