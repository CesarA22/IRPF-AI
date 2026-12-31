import { QueryClient } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf } from "@/lib/api/cliente";
import { servidor } from "@/test/servidor";
import { Edicoes, excessoDoNome, type Edicao } from "./edicoes";

beforeEach(() => definirCsrf(CSRF_MOCK));

// O que a pessoa vê é coberto em `renomear.test.tsx`. Aqui, o que nenhuma tela consegue pedir.
describe("Edicoes", () => {
  it("abrir de novo não desfaz a edição em curso, e nada se escreve nem se larga com o pedido no ar", async () => {
    let soltar = () => {};
    const solto = new Promise<void>((resolver) => (soltar = resolver));
    const pedidos: unknown[] = [];
    servidor.use(
      http.patch("*/v1/conversas/:id", async ({ request }) => {
        pedidos.push(await request.clone().json());
        await solto;
        return undefined; // segue para o handler padrão
      }),
    );
    const edicoes = new Edicoes(new QueryClient());
    edicoes.abrir(ID_DEMO, "Antigo");
    edicoes.escrever(ID_DEMO, "Novo");
    edicoes.abrir(ID_DEMO, "Antigo");
    expect(edicoes.da(ID_DEMO)).toEqual({ texto: "Novo", anterior: "Antigo", fase: "escrevendo" });

    const desfecho = edicoes.gravar(ID_DEMO, "Antigo");
    edicoes.abrir(ID_DEMO, "Antigo");
    edicoes.escrever(ID_DEMO, "Outro");
    edicoes.desistir(ID_DEMO);
    expect(edicoes.da(ID_DEMO)).toEqual({ texto: "Novo", anterior: "Antigo", fase: "gravando" });
    expect(await edicoes.gravar(ID_DEMO, "Antigo")).toBe("nada");
    soltar();
    expect(await desfecho).toBe("confirmada");
    expect(edicoes.da(ID_DEMO)).toBeNull();
    expect(pedidos).toEqual([{ titulo: "Novo" }]);
  });

  it("conta o nome confirmado a quem o mostra fora da lista, e só ele", async () => {
    const confirmado = vi.fn();
    const edicoes = new Edicoes(new QueryClient(), confirmado);
    servidor.use(http.patch("*/v1/conversas/:id", () => HttpResponse.error(), { once: true }));
    edicoes.abrir(ID_DEMO, "Antigo");
    edicoes.escrever(ID_DEMO, "Novo");
    expect(await edicoes.gravar(ID_DEMO, "Antigo")).toBe("falhou");
    expect(confirmado).not.toHaveBeenCalled();
    expect(await edicoes.gravar(ID_DEMO, "Antigo")).toBe("confirmada");
    expect(confirmado).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ id: ID_DEMO, titulo: "Novo", titulo_origem: "manual" }),
    );
  });

  it("desistir do que não chegou a ser pedido não relê nada", () => {
    const cliente = new QueryClient();
    const reler = vi.spyOn(cliente, "invalidateQueries");
    const edicoes = new Edicoes(cliente);
    edicoes.abrir(ID_DEMO, "Antigo");
    edicoes.escrever(ID_DEMO, "Novo");
    edicoes.desistir(ID_DEMO);
    expect(edicoes.da(ID_DEMO)).toBeNull();
    expect(reler).not.toHaveBeenCalled();
  });

  it("sem resposta em 15 s, a trava se desfaz e o texto fica", async () => {
    const prazo = new AbortController();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(prazo.signal);
    servidor.use(http.patch("*/v1/conversas/:id", () => new Promise<never>(() => {})));
    const edicoes = new Edicoes(new QueryClient());
    edicoes.abrir(ID_DEMO, "Antigo");
    edicoes.escrever(ID_DEMO, "Novo");
    const desfecho = edicoes.gravar(ID_DEMO, "Antigo");
    expect(timeout).toHaveBeenCalledExactlyOnceWith(15_000);
    prazo.abort(new DOMException("Passou do prazo.", "TimeoutError"));
    expect(await desfecho).toBe("falhou");
    expect(edicoes.da(ID_DEMO)).toEqual({ texto: "Novo", anterior: null, fase: "falhou" });
    timeout.mockRestore();
  });

  it("cada conversa tem a sua edição, e a lista das abertas só muda quando uma começa ou acaba", () => {
    const edicoes = new Edicoes(new QueryClient());
    const avisos = vi.fn();
    const parar = edicoes.assinar(avisos);
    edicoes.abrir("a", "Nome A");
    edicoes.abrir("b", "Nome B");
    const abertas = edicoes.emEdicao();
    expect(abertas).toEqual(["a", "b"]);
    edicoes.escrever("a", "Outro");
    expect(edicoes.emEdicao()).toBe(abertas);
    expect(edicoes.da("b")?.texto).toBe("Nome B");
    expect(avisos).toHaveBeenCalledTimes(3);

    edicoes.desistir("a");
    expect(edicoes.emEdicao()).toEqual(["b"]);
    parar();
    edicoes.desistir("b");
    expect(edicoes.emEdicao()).toEqual([]);
    expect(avisos).toHaveBeenCalledTimes(4);
  });

  it("o nome que a API deixou acima do teto não prende quem não mexeu nele", async () => {
    const pedido = vi.fn(() => HttpResponse.error());
    servidor.use(http.patch("*/v1/conversas/:id", pedido));
    // Até o #288, ela trocava cada ligadura "ﬁ" por duas letras depois de contar.
    const longo = "fi".repeat(120);
    const edicoes = new Edicoes(new QueryClient());
    edicoes.abrir(ID_DEMO, longo);
    expect(await edicoes.gravar(ID_DEMO, longo)).toBe("nada");
    expect(edicoes.da(ID_DEMO)).toBeNull();

    edicoes.abrir(ID_DEMO, longo);
    edicoes.escrever(ID_DEMO, `${longo}!`);
    expect(await edicoes.gravar(ID_DEMO, longo)).toBe("longo");
    expect(edicoes.da(ID_DEMO)?.fase).toBe("escrevendo");
    expect(pedido).not.toHaveBeenCalled();
  });

  it("sem edição aberta, escrever e gravar não fazem nada", async () => {
    servidor.use(http.patch("*/v1/conversas/:id", () => HttpResponse.error()));
    const edicoes = new Edicoes(new QueryClient());
    edicoes.escrever(ID_DEMO, "Novo");
    expect(await edicoes.gravar(ID_DEMO, "Antigo")).toBe("nada");
    expect(edicoes.da(ID_DEMO)).toBeNull();
  });
});

describe("excessoDoNome", () => {
  const LONGO = "a".repeat(130);
  const edicao = (texto: string, anterior: string | null = "Antigo"): Edicao => ({
    texto,
    anterior,
    fase: "escrevendo",
  });

  it.each([
    ["120 letras", "a".repeat(120), null],
    ["121 letras", "a".repeat(121), 121],
    ["120 caracteres fora do plano básico", "😀".repeat(120), null],
    ["121 caracteres fora do plano básico", "😀".repeat(121), 121],
    ["120 letras entre espaços", `  ${"a".repeat(120)}  `, null],
  ])("%s", (_, nome, esperado) => expect(excessoDoNome(edicao(nome), "Antigo")).toBe(esperado));

  it.each([
    ["o de quando o campo abriu", edicao(LONGO, LONGO), "Outro", null],
    ["o que a conversa mostra agora", edicao(` ${LONGO} `), LONGO, null],
    ["o mesmo, depois de um pedido sem confirmação", edicao(LONGO, null), LONGO, 130],
  ])("o nome comprido é %s", (_, comprida, atual, esperado) =>
    expect(excessoDoNome(comprida, atual)).toBe(esperado),
  );
});
