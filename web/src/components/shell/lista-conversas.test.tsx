import { act, screen, waitFor, within } from "@testing-library/react";
import type { QueryClient } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse, type JsonBodyType } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ID_DEMO, conversasDeExemplo } from "../../../mocks/dados.ts";
import { chaves } from "@/lib/api/conversas";
import { reler } from "@/lib/chat/cache";
import { Lista } from "@/test/lista";
import { NA_TELA, ouvirAnuncios, renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";

const params = vi.hoisted(() => ({ id: undefined as string | undefined }));
vi.mock("next/navigation", () => ({ useParams: () => params }));

beforeEach(() => {
  params.id = undefined;
  // Só o relógio é falso: os temporizadores seguem reais para o `findBy` funcionar.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(AGORA);
});

const titulosDe = (grupo: string) =>
  within(screen.getByRole("region", { name: grupo }))
    .getAllByRole("link")
    .map((link) => link.textContent);

describe("ListaConversas", () => {
  it("mostra o esqueleto e depois as conversas agrupadas por data", async () => {
    renderizar(<Lista />);
    expect(screen.getByRole("status", { name: "Carregando conversas" })).toBeInTheDocument();

    await screen.findByRole("region", { name: "Hoje" });
    expect(screen.getAllByRole("heading").map((h) => h.textContent)).toEqual([
      "Hoje",
      "Ontem",
      "Últimos 7 dias",
      "Últimos 30 dias",
      "Anteriores",
    ]);
    expect(titulosDe("Hoje")).toEqual([
      "Tipos de ativo por contribuinte",
      "Cálculo do imposto devido",
      "Pendências do dossiê CT-001",
    ]);
    expect(titulosDe("Ontem")).toHaveLength(2);
    expect(titulosDe("Anteriores")).toEqual([
      "DARF 6015 em renda variável",
      "Dependentes e pensão alimentícia",
    ]);
  });

  it("não lista conversa arquivada", async () => {
    renderizar(<Lista />);
    await screen.findByRole("region", { name: "Hoje" });
    expect(screen.queryByText("Carnê-leão de aluguéis")).not.toBeInTheDocument();
  });

  it("marca a conversa aberta e leva cada item à sua rota", async () => {
    params.id = ID_DEMO;
    renderizar(<Lista />);
    const aberta = await screen.findByRole("link", { name: "Tipos de ativo por contribuinte" });
    expect(aberta).toHaveAttribute("aria-current", "page");
    expect(aberta).toHaveAttribute("href", `/conversas/${ID_DEMO}`);
    expect(screen.getAllByRole("link").filter((l) => l.hasAttribute("aria-current"))).toHaveLength(1);
  });

  describe("o foco na linha de uma conversa", () => {
    const UMA = "Tipos de ativo por contribuinte";
    const lista = <Lista />;
    const naBarraENaGaveta = ({ barra = true, gaveta = true } = {}) => (
      <>
        <section aria-label="Barra" inert={!barra}>
          {lista}
        </section>
        {gaveta ? <section aria-label="Gaveta">{lista}</section> : null}
      </>
    );

    /** A releitura a traz com a data de ontem, abaixo de uma que chegou de outro aparelho. */
    async function mudarParaOntem(queryClient: QueryClient) {
      const [uma, ...outras] = conversasDeExemplo(AGORA).filter((c) => !c.arquivada);
      const deOntem = { ...uma!, atualizada_em: new Date(AGORA.getTime() - 24 * 3_600_000).toISOString() };
      const itens = [{ ...deOntem, id: "f".repeat(32), titulo: "De outro aparelho" }, deOntem, ...outras];
      servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
      await act(() => queryClient.refetchQueries({ queryKey: chaves.lista(false) }));
      await screen.findAllByRole("link", { name: "De outro aparelho" });
    }

    it.each([
      ["link", UMA],
      ["button", `Opções de ${UMA}`],
    ])("vai com ela para o grupo novo, no mesmo controle (%s), e não para a vizinha", async (papel, name) => {
      const { queryClient } = renderizar(lista);
      (await screen.findByRole(papel, { name })).focus();
      await mudarParaOntem(queryClient);
      expect(titulosDe("Ontem").slice(0, 2)).toEqual(["De outro aparelho", UMA]);
      const ontem = within(screen.getByRole("region", { name: "Ontem" }));
      expect(ontem.getByRole(papel, { name })).toHaveFocus();
    });

    it("continua na mesma lista, com a conversa à vista em duas", async () => {
      const { queryClient } = renderizar(naBarraENaGaveta());
      const gaveta = within(screen.getByRole("region", { name: "Gaveta" }));
      (await gaveta.findByRole("link", { name: UMA })).focus();
      await mudarParaOntem(queryClient);
      const ontem = within(gaveta.getByRole("region", { name: "Ontem" }));
      expect(ontem.getByRole("link", { name: UMA })).toHaveFocus();
    });

    it("a gaveta que abre não o tira da barra que se recolheu", async () => {
      const { rerender } = renderizar(naBarraENaGaveta({ gaveta: false }));
      const link = await screen.findByRole("link", { name: UMA });
      link.focus();
      rerender(naBarraENaGaveta({ barra: false }));
      expect(screen.getAllByRole("link", { name: UMA })).toHaveLength(2);
      expect(link).toHaveFocus();
    });
  });

  describe("título com o pseudônimo de um CPF", () => {
    const comToken = () => {
      const [primeira] = conversasDeExemplo(AGORA);
      const titulo = `Pendências do CPF <cpf:${"ab12".repeat(16)}>`;
      const itens = [{ ...primeira!, titulo, titulo_origem: "manual" }];
      servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
    };

    it("mostra [CPF], e é isso que o filtro encontra", async () => {
      comToken();
      const { container } = renderizar(<Lista filtro="[cpf]" />);
      expect(await screen.findByRole("link", { name: "Pendências do CPF [CPF]" })).toBeInTheDocument();
      expect(container.innerHTML).not.toMatch(/cpf:|ab12/i);
    });

    it("o filtro não olha dentro do pseudônimo", async () => {
      comToken();
      renderizar(<Lista filtro="ab12" />);
      expect(await screen.findByText("Nenhuma conversa com esse título.")).toBeInTheDocument();
    });
  });

  it("filtra pelo título, sem diferenciar maiúsculas", async () => {
    renderizar(<Lista filtro="IMÓVEL" />);
    await screen.findByRole("link", { name: "Documentos exigidos para imóvel" });
    expect(screen.getAllByRole("link").map((l) => l.textContent)).toEqual([
      "Documentos exigidos para imóvel",
      "Ganho de capital na alienação de imóvel",
    ]);
  });

  it("avisa quando o filtro não encontra nada", async () => {
    renderizar(<Lista filtro="não existe" />);
    expect(await screen.findByText("Nenhuma conversa com esse título.")).toBeInTheDocument();
  });

  it("mostra o estado vazio quando ainda não há conversa", async () => {
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens: [], proximo_cursor: null })));
    renderizar(<Lista />);
    expect(await screen.findByText("Suas conversas aparecem aqui.")).toBeInTheDocument();
  });

  it("mostra o erro com nova tentativa", async () => {
    let falhar = true;
    servidor.use(
      http.get("*/v1/conversas", () =>
        falhar
          ? HttpResponse.json({ error: { code: "erro_interno", message: "x" } }, { status: 500 })
          : HttpResponse.json({ itens: conversasDeExemplo(AGORA).slice(0, 1), proximo_cursor: null }),
      ),
    );
    renderizar(<Lista />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Não foi possível carregar as conversas.");

    falhar = false;
    await userEvent.click(screen.getByRole("button", { name: "Tentar de novo" }));
    expect(await screen.findByRole("link", { name: "Tipos de ativo por contribuinte" })).toBeInTheDocument();
  });

  it("carrega as mais antigas com o cursor da API", async () => {
    const todas = conversasDeExemplo(AGORA);
    const cursores: (string | null)[] = [];
    servidor.use(
      http.get("*/v1/conversas", ({ request }) => {
        const cursor = new URL(request.url).searchParams.get("cursor");
        cursores.push(cursor);
        return cursor === null
          ? HttpResponse.json({ itens: todas.slice(0, 2), proximo_cursor: "2" })
          : HttpResponse.json({ itens: todas.slice(2, 4), proximo_cursor: null });
      }),
    );
    renderizar(<Lista />);
    await userEvent.click(await screen.findByRole("button", { name: "Mostrar mais antigas" }));

    await screen.findByRole("link", { name: "Ranking de complexidade dos dossiês" });
    expect(screen.getAllByRole("link")).toHaveLength(4);
    expect(cursores).toEqual([null, "2"]);
    expect(screen.queryByRole("button", { name: "Mostrar mais antigas" })).not.toBeInTheDocument();
  });

  describe("as mais antigas que não vêm", () => {
    const FALHOU = "Não foi possível carregar as mais antigas.";
    const todas = conversasDeExemplo(AGORA);
    const erro = () => HttpResponse.json({ error: { code: "erro_interno", message: "x" } }, { status: 500 });
    const maisAntigas = () => screen.findByRole("button", { name: "Mostrar mais antigas" });

    /** A primeira página sempre vem. `segunda` responde pela página do cursor. Devolve quantas leituras houve. */
    function servir(segunda: () => HttpResponse<JsonBodyType> | Promise<HttpResponse<JsonBodyType>>) {
      const leituras = { primeira: 0 };
      servidor.use(
        http.get("*/v1/conversas", ({ request }) => {
          if (new URL(request.url).searchParams.has("cursor")) return segunda();
          leituras.primeira += 1;
          return HttpResponse.json({ itens: todas.slice(0, 2), proximo_cursor: "2" });
        }),
      );
      return leituras;
    }

    it("deixam na tela as que já estavam; cada tentativa é dita uma vez, e dá para repetir", async () => {
      let falhar = true;
      servir(() => (falhar ? erro() : HttpResponse.json({ itens: todas.slice(2, 4), proximo_cursor: "4" })));
      renderizar(<Lista />);
      const botao = await maisAntigas();
      const ouvidos = ouvirAnuncios();
      await userEvent.click(botao);
      expect(await screen.findByText(FALHOU, NA_TELA)).toBeInTheDocument();
      expect(botao).toHaveAccessibleDescription(FALHOU);
      expect(screen.getAllByRole("link")).toHaveLength(2);
      await waitFor(() => expect(ouvidos).toEqual([FALHOU]));
      // O texto continua na tela enquanto a nova tentativa corre: parado, ele não diz que ela também falhou.
      await userEvent.click(botao);
      await waitFor(() => expect(ouvidos).toEqual([FALHOU, FALHOU]));
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();

      falhar = false;
      await userEvent.click(botao);
      await screen.findByRole("link", { name: "Ranking de complexidade dos dossiês" });
      expect(screen.queryByText(FALHOU, NA_TELA)).not.toBeInTheDocument();
      expect(botao).toBeEnabled();
      expect(botao).not.toHaveAccessibleDescription();
      expect(ouvidos).toHaveLength(2);
    });

    it("com a lista relida logo depois, a falha ainda é dita uma vez e continua na tela", async () => {
      const resposta = Promise.withResolvers<void>();
      const leituras = servir(() => resposta.promise.then(erro));
      const { queryClient } = renderizar(<Lista />);
      const botao = await maisAntigas();
      const ouvidos = ouvirAnuncios();
      await userEvent.click(botao);
      // O que um nome novo pede quando a API responde a ele. A lista espera a página em curso para ser relida.
      reler(queryClient, null);
      resposta.resolve();
      await waitFor(() => expect(leituras.primeira).toBe(2));
      await waitFor(() => expect(queryClient.isFetching()).toBe(0));
      expect(ouvidos).toEqual([FALHOU]);
      expect(await maisAntigas()).toHaveAccessibleDescription(FALHOU);
    });

    it("porque a sessão terminou no meio, não são uma falha", async () => {
      servir(() => new Promise(() => {}));
      const { queryClient } = renderizar(<Lista />);
      const botao = await maisAntigas();
      const ouvidos = ouvirAnuncios();
      await userEvent.click(botao);
      await act(async () => {
        queryClient.clear();
        await delay(20);
      });
      expect(ouvidos).toEqual([]);
    });
  });
});
