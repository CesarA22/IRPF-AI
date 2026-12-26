import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { useEffect, useState, type ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import {
  conversaDeExemplo,
  conversasDeExemplo,
  ID_ABSTENCAO,
  ID_COMPARTILHADA,
  ID_DEMO,
  ID_ERRO,
} from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { ContextoDoShell } from "@/components/shell/contexto";
import { api, definirCsrf } from "@/lib/api/cliente";
import type { Citacao, Conversa } from "@/lib/api/tipos";
import { chaves } from "@/lib/api/conversas";
import { abrirTurno } from "@/lib/chat/abrir-turno";
import { useChegada } from "@/lib/chat/provedor";
import { segurarOChat } from "@/test/chat";
import { COM_CPF, NOME_LEGIVEL } from "@/test/cpf-no-nome";
import { Lista } from "@/test/lista";
import { NA_TELA, ouvirAnuncios, regiaoDeAnuncios, renderizar } from "@/test/render";
import { AGORA, handlers, servidor } from "@/test/servidor";
import { TelaConversa } from "./tela-conversa";

vi.mock("next/navigation", () => ({ useParams: () => ({}), useRouter: () => ({ push: vi.fn() }) }));

const comShell = (elemento: ReactElement) => (
  <ContextoDoShell
    value={{ lateralAberta: true, alternarLateral: vi.fn(), abrirMenu: vi.fn(), depoisDoMenu: vi.fn() }}
  >
    {elemento}
  </ContextoDoShell>
);
const noShell = (elemento: ReactElement) => renderizar(comShell(elemento));

const painel = () => screen.getByRole("complementary", { name: "Fontes da resposta", hidden: true });

describe("TelaConversa", () => {
  it("carrega a conversa: esqueleto, depois título, pergunta e resposta", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    expect(screen.getByRole("status", { name: "Carregando conversa" })).toBeInTheDocument();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" }),
    ).toBeVisible();
    expect(
      screen.getByText("Quais tipos de ativo existem e quais contribuintes os usam?"),
    ).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Resposta do assistente" })).toBeInTheDocument();
    expect(painel()).toHaveAttribute("inert");
  });

  it("com a conversa que veio do servidor, mostra o conteúdo de imediato, sem esqueleto", () => {
    noShell(<TelaConversa id={ID_DEMO} inicial={conversaDeExemplo(ID_DEMO, AGORA)} />);

    expect(screen.queryByRole("status", { name: "Carregando conversa" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" })).toBeVisible();
    expect(screen.getByRole("article", { name: "Resposta do assistente" })).toBeInTheDocument();
  });

  it.each(COM_CPF)("mostra [CPF] no título que tem um CPF %s", (_, titulo) => {
    const conversa = conversaDeExemplo(ID_DEMO, AGORA)!;
    noShell(<TelaConversa id={ID_DEMO} inicial={{ ...conversa, titulo, titulo_origem: "manual" }} />);
    expect(screen.getByRole("heading", { level: 1, name: NOME_LEGIVEL })).toBeVisible();
  });

  it("abre o painel na fonte clicada e fecha pelo botão", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    const imovel = (await screen.findByText(/“Imóvel”/)).closest("li")!;
    await userEvent.click(within(imovel).getByRole("button", { name: /^Fonte 3/ }));

    expect(painel()).not.toHaveAttribute("inert");
    const fontes = within(painel()).getAllByRole("listitem");
    expect(fontes).toHaveLength(9);
    const emFoco = fontes.filter((fonte) => fonte.getAttribute("aria-current") === "true");
    expect(emFoco).toHaveLength(1);
    expect(within(emFoco[0]!).getByRole("heading", { name: "Imóvel" })).toBeInTheDocument();
    expect(within(emFoco[0]!).getByText("TI-IMOVEL")).toBeInTheDocument();

    await userEvent.click(within(painel()).getByRole("button", { name: "Fechar fontes" }));
    expect(painel()).toHaveAttribute("inert");
  });

  it("alterna o painel pelo botão Fontes, que reflete o estado", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    const botao = await screen.findByRole("button", { name: "Fontes" });
    expect(botao).toHaveAttribute("aria-pressed", "false");

    await userEvent.click(botao);
    expect(botao).toHaveAttribute("aria-pressed", "true");
    expect(painel()).not.toHaveAttribute("inert");

    await userEvent.click(botao);
    expect(botao).toHaveAttribute("aria-pressed", "false");
  });

  it("sinaliza a fonte proposta no painel", async () => {
    noShell(<TelaConversa id={ID_DEMO} />);
    await userEvent.click(await screen.findByRole("button", { name: "Fontes" }));
    const cripto = within(painel()).getByRole("heading", { name: "Criptoativo" }).closest("li")!;
    expect(within(cripto).getByText("proposto")).toBeInTheDocument();
    expect(within(cripto).getByText("IA")).toBeInTheDocument();
  });

  describe("com citações hostis, na resposta e no painel aberto", () => {
    const TOKEN = `<cpf:${"ab12".repeat(16)}>`;

    /** A API devolve a conversa de exemplo com outras citações, todas na primeira afirmação. */
    async function abrir(citacoes: Partial<Citacao>[]) {
      const conversa = conversaDeExemplo(ID_DEMO, AGORA)!;
      const todas = citacoes.map((c) => ({ status: null, origem: null, texto: null, props: {}, ...c }));
      const mensagens = conversa.mensagens.map((m) => {
        if (m.papel !== "assistant") return m;
        const afirmacao = { ...m.afirmacoes[0]!, citacoes: todas.map((c) => c.ref) };
        return { ...m, citacoes: todas, tabelas: [], afirmacoes: [afirmacao] };
      });
      servidor.use(http.get("*/v1/conversas/:id", () => HttpResponse.json({ ...conversa, mensagens })));
      noShell(<TelaConversa id={ID_DEMO} />);
      await userEvent.click(await screen.findByRole("button", { name: /^Fonte 1: / }));
      return within(painel()).getAllByRole("listitem");
    }

    it.each(["constructor", "toString", "__proto__", "hasOwnProperty"])(
      "o nome `%s`, que todo objeto herda, é um texto como outro",
      async (nome) => {
        const props = JSON.parse(`{"${nome}": "${nome}", "situacao": "${nome}"}`) as Citacao["props"];
        const [item, saldo, consulta, novo] = await abrir([
          { ref: "ItemPatrimonial:I-1", label: "ItemPatrimonial", props: { ...props, identificador: nome } },
          { ref: "Saldo:S-1", label: "Saldo", props: { valor: 1234.5, moeda: nome } },
          { ref: "Consulta:1", label: "Consulta", props: { ferramenta: nome } },
          { ref: `${nome}:N-1`, label: nome, props: { ...props, nome: "Nó novo" } },
        ]);
        expect(screen.getByRole("button", { name: `Fonte 1: Item patrimonial, ${nome}` })).toBeVisible();
        expect(within(item!).getByRole("heading")).toHaveTextContent(nome);
        expect(within(item!).getByText("situação").nextSibling).toHaveTextContent(
          nome.replaceAll("_", " ").trim(),
        );
        expect(within(saldo!).getByRole("heading")).toHaveTextContent("1.234,50");
        expect(within(saldo!).getByText("moeda").nextSibling).toHaveTextContent(nome);
        expect(within(consulta!).getAllByText(nome).length).toBeGreaterThan(0);
        expect(within(novo!).getAllByText(nome).length).toBeGreaterThan(0);
        expect(within(novo!).getByRole("heading")).toHaveTextContent("Nó novo");
      },
    );

    it("o pseudônimo de CPF não aparece em lugar nenhum, e cada marcador leva à fonte dele", async () => {
      const fontes = await abrir([
        { ref: "Consulta:1", label: "Consulta", props: { ferramenta: `itens de ${TOKEN}` } },
        { ref: `PessoaJuridica:${TOKEN}`, label: "PessoaJuridica", props: { nome: `Firma de ${TOKEN}` } },
        {
          ref: `Documento:${TOKEN}`,
          label: "Documento",
          texto: `Titular ${TOKEN}`,
          props: { versao: TOKEN },
        },
        { ref: "Novo:N-1", label: TOKEN, props: { [TOKEN]: TOKEN } },
      ]);
      expect(within(fontes[0]!).getAllByText("itens de [CPF]")).toHaveLength(2);
      expect(document.body.innerHTML).not.toMatch(/cpf:|ab12/i);
      await userEvent.click(screen.getByRole("button", { name: "Fonte 2: Pessoa jurídica, Firma de [CPF]" }));
      expect(fontes[1]).toHaveAttribute("aria-current", "true");
    });
  });

  it("mostra a pergunta que ficou sem resposta, sem botão de fontes", async () => {
    noShell(<TelaConversa id={ID_ERRO} />);
    const ouvidos = ouvirAnuncios();
    expect(await screen.findByText(/O serviço de IA está indisponível no momento\./)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Fontes" })).not.toBeInTheDocument();
    // Já estava na conversa: é lido com o resto dela, e não anunciado.
    expect(ouvidos).toEqual([]);
  });

  it.each([
    ["a conversa não existe", "0".repeat(32)],
    // A API responde 422, e não 404: tentar de novo não resolveria.
    ["o endereço está incompleto", ID_DEMO.slice(1)],
  ])("explica quando %s", async (_, id) => {
    noShell(<TelaConversa id={id} />);
    expect(await screen.findByRole("heading", { name: "Conversa não encontrada" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Nova conversa" })).toHaveAttribute("href", "/");
  });

  describe("a página lida antes de o nome mudar", () => {
    /** A lista já tem o nome novo quando a página, ainda com o antigo, chega. */
    async function abrir(daApi: string) {
      const antiga = conversaDeExemplo(ID_DEMO, AGORA)!;
      const pedidos: string[] = [];
      const nova = (titulo: string) => ({ titulo, titulo_origem: "manual" as const });
      const resumo = conversasDeExemplo(AGORA).find((c) => c.id === ID_DEMO)!;
      let daLista = "Ativos por titular";
      servidor.use(
        http.get("*/v1/conversas", () => {
          pedidos.push("lista");
          return HttpResponse.json({ itens: [{ ...resumo, ...nova(daLista) }], proximo_cursor: null });
        }),
        http.get("*/v1/conversas/:id", () => {
          pedidos.push("conversa");
          return HttpResponse.json({ ...antiga, ...nova(daApi) });
        }),
      );
      const { rerender } = noShell(<Lista />);
      await screen.findByRole("link", { name: "Ativos por titular" });
      daLista = daApi;
      rerender(
        comShell(
          <>
            <Lista />
            <TelaConversa id={ID_DEMO} inicial={antiga} />
          </>,
        ),
      );
      return pedidos;
    }
    const titulo = () => screen.getByRole("heading", { level: 1 });

    it("abre com o nome da lista e as mensagens da página, e relê as duas", async () => {
      const pedidos = await abrir("Ativos por titular");
      expect(titulo()).toHaveTextContent("Ativos por titular");
      expect(screen.getByRole("article", { name: "Resposta do assistente" })).toBeInTheDocument();
      await waitFor(() => expect(pedidos.toSorted()).toEqual(["conversa", "lista", "lista"]));
      await act(() => delay(50));
      expect(titulo()).toHaveTextContent("Ativos por titular");
      expect(screen.getByRole("article", { name: "Resposta do assistente" })).toBeInTheDocument();
    });

    it("com o nome antigo nas duas e a lista por reler, a conversa também é relida", async () => {
      const antiga = conversaDeExemplo(ID_DEMO, AGORA)!;
      const lista = <Lista />;
      const { rerender, queryClient } = noShell(lista);
      await screen.findByRole("link", { name: antiga.titulo });
      // A API gravou o nome sem a resposta chegar, e a releitura da lista falhou.
      const nova = { ...antiga, titulo: "Ativos por titular", titulo_origem: "manual" as const };
      servidor.use(
        http.get("*/v1/conversas", () => HttpResponse.error()),
        http.get("*/v1/conversas/:id", () => HttpResponse.json(nova)),
      );
      await act(() => queryClient.refetchQueries({ queryKey: chaves.lista(false) }));
      rerender(
        comShell(
          <>
            {lista}
            <TelaConversa id={ID_DEMO} inicial={antiga} />
          </>,
        ),
      );
      expect(titulo()).toHaveTextContent(antiga.titulo);
      await waitFor(() => expect(titulo()).toHaveTextContent("Ativos por titular"));
    });

    it("se a lista é que estava velha, as duas ficam com o que a API tem", async () => {
      await abrir("Nome de outra aba");
      await waitFor(() => expect(titulo()).toHaveTextContent("Nome de outra aba"));
      expect(await screen.findByRole("link", { name: "Nome de outra aba" })).toBeInTheDocument();
    });
  });

  it("oferece nova tentativa quando a API falha", async () => {
    let falhar = true;
    servidor.use(
      http.get("*/v1/conversas/:id", () => {
        if (falhar)
          return HttpResponse.json({ error: { code: "erro_interno", message: "x" } }, { status: 500 });
        return undefined; // segue para o handler padrão
      }),
    );
    noShell(<TelaConversa id={ID_DEMO} />);
    expect(
      await screen.findByRole("heading", { name: "Não foi possível carregar a conversa" }),
    ).toBeInTheDocument();

    falhar = false;
    await userEvent.click(screen.getByRole("button", { name: "Tentar de novo" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" }),
    ).toBeVisible();
  });
});

describe("TelaConversa: a releitura que falha", () => {
  /** A conversa lida, e a leitura seguinte (a do diálogo de compartilhar) com esta resposta. */
  async function reler(status: number, code: string) {
    noShell(<TelaConversa id={ID_COMPARTILHADA} />);
    await screen.findAllByRole("article", { name: "Resposta do assistente" });
    let leituras = 0;
    servidor.use(
      http.get("*/v1/conversas/:id", () => {
        leituras += 1;
        return HttpResponse.json({ error: { code, message: "x" } }, { status });
      }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Compartilhar" }));
    await waitFor(() => expect(leituras).toBe(1));
    // A resposta chega à tela um instante depois de sair do mock.
    await act(() => delay(50));
  }

  it("deixa na tela a conversa que já foi lida, com o diálogo aberto e o link", async () => {
    await reler(502, "api_indisponivel");
    const dialogo = screen.getByRole("dialog", { name: "Compartilhar conversa" });
    expect(within(dialogo).getByRole("textbox", { name: "Link público" })).toBeVisible();
    expect(
      screen.getAllByRole("article", { name: "Resposta do assistente", hidden: true }).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText("Não foi possível carregar a conversa")).not.toBeInTheDocument();
  });

  it("tira da tela a conversa que não existe mais", async () => {
    await reler(404, "conversa_nao_encontrada");
    expect(screen.getByRole("heading", { name: "Conversa não encontrada" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
  });
});

// Sem pausa entre as teclas: em máquina carregada, a pausa padrão estoura o prazo do teste.
const teclado = userEvent.setup({ delay: null });

// Vários passos por teste, cada um com a sua folga: em máquina carregada, a soma passa do prazo padrão.
describe("TelaConversa: enviar uma pergunta", { timeout: 20_000 }, () => {
  const SEGUNDA = "E quais itens estão sem documento?";
  const campo = () => screen.getByLabelText("Pergunta");
  const botao = () => screen.getByRole("button", { name: "Enviar pergunta" });
  const respostas = () => screen.queryAllByRole("article", { name: "Resposta do assistente" });
  const andamento = () => screen.getByRole("status", { name: "Andamento da resposta" });
  const COM_FOLGA = { timeout: 4000 };

  /** A conversa de exemplo aberta, com o chat preso até o teste soltar. */
  async function aberta(): Promise<() => void> {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    const soltar = segurarOChat();
    noShell(<TelaConversa id={ID_DEMO} />);
    await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
    expect(respostas()).toHaveLength(1);
    return soltar;
  }

  it("Enter: a pergunta entra na conversa na hora, o andamento aparece e a resposta chega", async () => {
    const soltar = await aberta();
    expect(andamento()).toBeEmptyDOMElement();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);

    expect(screen.getByText(SEGUNDA)).toBeInTheDocument();
    expect(campo()).toHaveValue("");
    expect(andamento()).toHaveTextContent("Enviando a pergunta");

    soltar();
    // Antes de a verificação terminar aparece só a etapa: nenhum texto de resposta.
    await waitFor(() => {
      expect(andamento()).toHaveTextContent("Verificando as fontes");
      expect(respostas()).toHaveLength(1);
    }, COM_FOLGA);

    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    // A pergunta aparece uma vez só.
    expect(screen.getAllByText(SEGUNDA)).toHaveLength(1);
  });

  it("diz ao leitor de tela que cada resposta chegou, uma vez por resposta", async () => {
    const soltar = await aberta();
    const ouvidos = ouvirAnuncios();
    soltar();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    expect(ouvidos).toEqual(["Resposta recebida."]);

    await teclado.type(campo(), "E os imóveis?{Enter}");
    await waitFor(() => expect(respostas()).toHaveLength(3), COM_FOLGA);
    expect(ouvidos).toEqual(["Resposta recebida.", "Resposta recebida."]);
  });

  it("diz ao leitor de tela por que a resposta não chegou, e de novo se a nova tentativa também falha", async () => {
    const soltar = await aberta();
    const ouvidos = ouvirAnuncios();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);
    await teclado.type(campo(), "{Escape}");
    await screen.findByText("Você interrompeu esta resposta.", NA_TELA, COM_FOLGA);
    expect(ouvidos).toEqual(["Você interrompeu esta resposta."]);

    await teclado.click(screen.getByRole("button", { name: "Tentar de novo" }));
    await teclado.type(campo(), "{Escape}");
    await screen.findByText("Você interrompeu esta resposta.", NA_TELA, COM_FOLGA);
    expect(ouvidos).toEqual(["Você interrompeu esta resposta.", "Você interrompeu esta resposta."]);
    soltar();
  });

  it("quem sai da conversa e volta com a pergunta em andamento ouve o desfecho", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    const soltar = segurarOChat();
    const { rerender } = noShell(<TelaConversa key={ID_DEMO} id={ID_DEMO} />);
    await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
    const ouvidos = ouvirAnuncios();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);

    rerender(comShell(<TelaConversa key={ID_ERRO} id={ID_ERRO} />));
    await screen.findByText(/O serviço de IA está indisponível no momento\./);
    rerender(comShell(<TelaConversa key={ID_DEMO} id={ID_DEMO} />));
    expect(ouvidos).toEqual([]);
    soltar();
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    expect(ouvidos).toEqual(["Resposta recebida."]);
  });

  it("a pergunta que a pessoa parou continua com o mesmo aviso depois de ela enviar outra", async () => {
    const soltar = await aberta();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);
    await teclado.type(campo(), "{Escape}");
    await screen.findByText("Você interrompeu esta resposta.", NA_TELA, COM_FOLGA);

    const ouvidos = ouvirAnuncios();
    soltar();
    await teclado.type(campo(), "E os imóveis?{Enter}");
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    expect(screen.getByText("Você interrompeu esta resposta.", NA_TELA)).not.toHaveClass("text-danger");
    // Só o que é da pergunta nova é anunciado.
    expect(ouvidos).toEqual(["Resposta recebida."]);
  });

  it("a pergunta que não chegou à API continua no lugar, com o motivo, depois da resposta à seguinte", async () => {
    const soltar = await aberta();
    soltar();
    // As duas caem com a retomada automática, e a API nunca soube de nenhuma.
    const queda = () => http.post("*/v1/chat", () => HttpResponse.error(), { once: true });
    const CAIU = "A conexão caiu antes de a resposta chegar.";
    for (const [n, texto] of ["Primeira sem rede?", "Segunda sem rede?"].entries()) {
      servidor.use(queda(), queda());
      await teclado.type(campo(), `${texto}{Enter}`);
      await waitFor(() => expect(screen.getAllByText(CAIU, NA_TELA)).toHaveLength(n + 1), COM_FOLGA);
    }

    const lidas: string[] = [];
    servidor.events.on("response:mocked", async ({ request, response }) => {
      if (request.method !== "GET" || !request.url.endsWith(`/v1/conversas/${ID_DEMO}`)) return;
      lidas.push(await response.clone().text());
    });
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    // A releitura traz só o que a API tem.
    await waitFor(() => expect(lidas.at(-1)).toContain(SEGUNDA), COM_FOLGA);
    expect(lidas.at(-1)).not.toContain("sem rede");

    const conversa = screen.getByRole("main").textContent ?? "";
    const ordem = ["Quais tipos de ativo", "Primeira sem rede?", "Segunda sem rede?", SEGUNDA].map((t) =>
      conversa.indexOf(t),
    );
    expect(ordem).toEqual([...ordem].sort((a, b) => a - b));
    expect(ordem).not.toContain(-1);
    expect(screen.getAllByText(CAIU, NA_TELA)).toHaveLength(2);
    // Só a última pergunta parada pode ser tentada de novo, e a última foi respondida.
    expect(screen.queryByRole("button", { name: "Tentar de novo" })).not.toBeInTheDocument();
  });

  it("pergunta com CPF: aparece com [CPF] na hora, e a releitura não muda nada na tela", async () => {
    // CPF sintético, com dígito verificador válido: o mesmo dos testes da API.
    const soltar = await aberta();
    await teclado.type(campo(), "Pendências do CPF 529.982.247-25?{Enter}");
    expect(screen.getByText("Pendências do CPF [CPF]?")).toBeInTheDocument();

    const releituras = vi.fn();
    servidor.events.on("response:mocked", ({ request }) => {
      if (request.method === "GET" && request.url.endsWith(`/v1/conversas/${ID_DEMO}`)) releituras();
    });
    soltar();
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    await waitFor(() => expect(releituras).toHaveBeenCalled(), COM_FOLGA);

    expect(screen.getByText("Pendências do CPF [CPF]?")).toBeInTheDocument();
    expect(document.body.innerHTML).not.toMatch(/529|cpf:/);
  });

  it("o botão envia do mesmo jeito", async () => {
    const soltar = await aberta();
    await teclado.type(campo(), SEGUNDA);
    await teclado.click(botao());

    expect(screen.getByText(SEGUNDA)).toBeInTheDocument();
    expect(campo()).toHaveValue("");
    soltar();
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
  });

  it("com uma resposta em andamento, dá para escrever a próxima, mas ela só sai depois", async () => {
    const soltar = await aberta();
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);
    await teclado.type(campo(), "E os imóveis?{Enter}");

    expect(campo()).toHaveValue("E os imóveis?");
    expect(screen.queryByRole("button", { name: "Enviar pergunta" })).not.toBeInTheDocument();
    // Só no campo: a pergunta ainda não entrou na conversa.
    expect(screen.queryByText("E os imóveis?", { ignore: "textarea" })).not.toBeInTheDocument();

    soltar();
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    expect(botao()).toBeEnabled();
    await teclado.click(botao());
    expect(screen.getByText("E os imóveis?", { ignore: "textarea" })).toBeInTheDocument();
    await waitFor(() => expect(respostas()).toHaveLength(3), COM_FOLGA);
  });

  it("a pergunta enviada sobe para o alto da área de leitura", async () => {
    await aberta();
    const rolar = vi.spyOn(Element.prototype, "scrollIntoView");
    await teclado.type(campo(), `${SEGUNDA}{Enter}`);

    await waitFor(() => expect(rolar).toHaveBeenCalledWith({ block: "start" }));
    expect(rolar.mock.contexts[0]).toContainElement(screen.getByText(SEGUNDA));
    rolar.mockRestore();
  });

  it("serviço de IA fora do ar: a pergunta fica na conversa com o motivo, e o campo volta a enviar", async () => {
    const soltar = await aberta();
    soltar();
    await teclado.type(campo(), "E agora? #llm_indisponivel{Enter}");

    expect(
      await screen.findByText(/O serviço de IA está indisponível no momento\./, undefined, COM_FOLGA),
    ).toBeInTheDocument();
    expect(andamento()).toBeEmptyDOMElement();
    expect(respostas()).toHaveLength(1);
    await teclado.type(campo(), SEGUNDA);
    expect(botao()).toBeEnabled();
  });

  // A retomada automática espera 1 s de verdade.
  describe("parar e tentar de novo", () => {
    const tentar = () => screen.getByRole("button", { name: "Tentar de novo" });

    it("parar: a pergunta fica com o aviso, sem alarme, e tentar de novo responde no mesmo lugar", async () => {
      const soltar = await aberta();
      await teclado.type(campo(), `${SEGUNDA}{Enter}`);
      await teclado.click(screen.getByRole("button", { name: "Parar resposta" }));

      const aviso = await screen.findByText("Você interrompeu esta resposta.", NA_TELA, COM_FOLGA);
      expect(aviso).not.toHaveClass("text-danger");
      expect(andamento()).toBeEmptyDOMElement();
      expect(botao()).toBeInTheDocument();
      expect(respostas()).toHaveLength(1);

      soltar();
      await teclado.click(tentar());
      expect(screen.queryByText("Você interrompeu esta resposta.", NA_TELA)).not.toBeInTheDocument();
      // O botão some com a nova tentativa: o foco não se perde, vai para o campo.
      expect(campo()).toHaveFocus();
      await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
      expect(screen.getAllByText(SEGUNDA)).toHaveLength(1);
      expect(screen.queryByRole("button", { name: "Tentar de novo" })).not.toBeInTheDocument();
    });

    it("Esc no campo também para a resposta", async () => {
      await aberta();
      await teclado.type(campo(), `${SEGUNDA}{Enter}`);
      await teclado.type(campo(), "{Escape}");
      expect(
        await screen.findByText("Você interrompeu esta resposta.", NA_TELA, COM_FOLGA),
      ).toBeInTheDocument();
    });

    it("conexão que cai: avisa, e tentar de novo responde quando a rede volta", async () => {
      const soltar = await aberta();
      soltar();
      // A primeira tentativa e a retomada automática caem.
      const queda = () => http.post("*/v1/chat", () => HttpResponse.error(), { once: true });
      servidor.use(queda(), queda());
      await teclado.type(campo(), `${SEGUNDA}{Enter}`);

      expect(
        await screen.findByText("A conexão caiu antes de a resposta chegar.", undefined, COM_FOLGA),
      ).toHaveClass("text-danger");
      await teclado.click(tentar());
      await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    });

    it("erro que a repetição resolve: o motivo aparece com o botão, e a nova tentativa responde", async () => {
      const soltar = await aberta();
      soltar();
      await teclado.type(campo(), "E agora? #resposta_nao_gravada{Enter}");

      expect(
        await screen.findByText(
          "Não foi possível responder a esta pergunta. Tente de novo.",
          undefined,
          COM_FOLGA,
        ),
      ).toBeInTheDocument();
      await teclado.click(tentar());
      await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
      expect(screen.queryByRole("button", { name: "Tentar de novo" })).not.toBeInTheDocument();
    });
  });

  describe("com a mesma conversa aberta em outra aba (#182)", () => {
    const DE_OUTRA_ABA = "Quais passivos cada contribuinte tem?";
    const tentar = () => screen.getByRole("button", { name: "Tentar de novo" });

    /** A conversa de cima para baixo: o texto de cada pergunta, "resposta" e a etapa em andamento. */
    const naOrdem = () =>
      [...screen.getByRole("main").firstElementChild!.children]
        .filter((item) => !item.classList.contains("sr-only"))
        .map((item) =>
          item.querySelector("article") ? "resposta" : (item.querySelector("h2 + p") ?? item).textContent,
        );

    /** Esta aba pergunta e para. Outra pergunta em seguida e é respondida. Esta relê a conversa. */
    async function paradaComOutraDepois() {
      definirCsrf(CSRF_MOCK);
      servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
      const soltar = segurarOChat();
      const { queryClient } = noShell(<TelaConversa id={ID_DEMO} />);
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
      const daDemo = naOrdem();
      await teclado.type(campo(), `${SEGUNDA}{Enter}`);
      await teclado.type(campo(), "{Escape}");
      await screen.findByText("Você interrompeu esta resposta.", NA_TELA, COM_FOLGA);
      // O pedido que esta aba abandonou chega à API, que o guarda como interrompido.
      soltar();
      await waitFor(async () => {
        const { mensagens } = await api<Conversa>(`/v1/conversas/${ID_DEMO}`);
        expect(mensagens.at(-1)).toMatchObject({ conteudo: SEGUNDA, estado: "interrompida" });
      }, COM_FOLGA);
      const { eventos } = await abrirTurno({
        pergunta: DE_OUTRA_ABA,
        conversaId: ID_DEMO,
        turnoId: "0b1b2c3d4e5f60718293a4b5c6d7e8f9",
      });
      for await (const evento of eventos) void evento;
      const reler = () =>
        act(async () => {
          await queryClient.refetchQueries({ queryKey: chaves.conversa(ID_DEMO) });
          // A consulta avisa a tela no instante seguinte.
          await delay(0);
        });
      await reler();
      return { daDemo, reler };
    }

    it("a pergunta retomada não sai do lugar: parada, em andamento, respondida e depois da releitura", async () => {
      const { daDemo, reler } = await paradaComOutraDepois();
      const DEPOIS = [DE_OUTRA_ABA, "resposta"];
      expect(naOrdem()).toEqual([...daDemo, SEGUNDA, ...DEPOIS]);

      const instantes: string[][] = [];
      new MutationObserver(() => instantes.push(naOrdem())).observe(screen.getByRole("main"), {
        childList: true,
        subtree: true,
      });
      const soltar = segurarOChat();
      await teclado.click(tentar());
      expect(naOrdem()).toEqual([...daDemo, SEGUNDA, "Tentando de novo", ...DEPOIS]);
      expect(andamento()).toHaveTextContent("Tentando de novo");

      soltar();
      await waitFor(() => expect(naOrdem()).toEqual([...daDemo, SEGUNDA, "resposta", ...DEPOIS]), COM_FOLGA);
      await reler();
      expect(naOrdem()).toEqual([...daDemo, SEGUNDA, "resposta", ...DEPOIS]);
      // Nem de passagem, entre o fim da resposta e a releitura.
      expect(instantes.length).toBeGreaterThan(1);
      for (const instante of instantes) expect(instante.indexOf(SEGUNDA)).toBe(daDemo.length);
    });

    it("o leitor de tela acompanha as etapas por uma região só, que não sai do lugar", async () => {
      const { daDemo } = await paradaComOutraDepois();
      const regiao = andamento();
      const mudancas: MutationRecord[] = [];
      new MutationObserver((novas) => mudancas.push(...novas)).observe(regiao.parentElement!, {
        childList: true,
      });
      const soltar = segurarOChat();
      await teclado.click(tentar());
      expect(regiao).toHaveTextContent("Tentando de novo");
      const linha = screen.getByText("Tentando de novo", { ignore: "[role=status]" });
      expect(linha).toHaveAttribute("aria-hidden", "true");
      soltar();
      await waitFor(() => expect(regiao).toBeEmptyDOMElement(), COM_FOLGA);
      // A pergunta seguinte vai para o fim, e a região continua onde estava.
      await teclado.type(campo(), "E os imóveis?{Enter}");
      await waitFor(() => expect(naOrdem()).toHaveLength(daDemo.length + 6), COM_FOLGA);
      expect(andamento()).toBe(regiao);
      const mexidos = mudancas.flatMap(({ addedNodes, removedNodes }) => [...addedNodes, ...removedNodes]);
      expect(mexidos).not.toContain(regiao);
    });
  });

  describe("ao abrir a conversa: o foco e o anúncio", () => {
    const turnoDe = (id: string) => conversaDeExemplo(id, AGORA)!.mensagens[0]!.turno_id;

    /**
     * Como a tela inicial faz ao ir para a conversa que acabou de criar. Com `desvio`, a pessoa
     * escolhe outra conversa no meio da ida, e é essa que abre primeiro.
     */
    function VindoDeUmEnvio({ id, desvio = id }: { id: string; desvio?: string }) {
      const chegada = useChegada();
      const [anotado, setAnotado] = useState(false);
      const [visita, setVisita] = useState(0);
      useEffect(() => {
        chegada.anotar(id, turnoDe(id));
        setAnotado(true);
      }, [chegada, id]);
      return (
        <>
          <button type="button" onClick={() => setVisita((n) => n + 1)}>
            Abrir pela lista
          </button>
          {anotado ? <TelaConversa key={visita} id={visita === 0 ? desvio : id} /> : null}
        </>
      );
    }

    it("quem chega por um envio fica com o foco no campo, mesmo com a resposta já pronta", async () => {
      noShell(<VindoDeUmEnvio id={ID_DEMO} />);
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
      expect(campo()).toHaveFocus();
    });

    it("quem já escreve em outro campo quando a conversa abre continua nele", async () => {
      noShell(
        <>
          <input aria-label="Outro campo" autoFocus />
          <VindoDeUmEnvio id={ID_DEMO} />
        </>,
      );
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
      expect(screen.getByRole("textbox", { name: "Outro campo" })).toHaveFocus();
    });

    it("resposta que terminou antes de a conversa montar: é anunciada numa região que já existia", async () => {
      noShell(<VindoDeUmEnvio id={ID_DEMO} />);
      const regiao = regiaoDeAnuncios();
      const ouvidos = ouvirAnuncios();
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
      await waitFor(() => expect(ouvidos).toEqual(["Resposta recebida."]));
      expect(regiaoDeAnuncios()).toBe(regiao);
    });

    it("falha que terminou antes de a conversa montar: o motivo é anunciado do mesmo jeito", async () => {
      const conversa = conversaDeExemplo(ID_DEMO, AGORA)!;
      const semResposta = conversa.mensagens
        .filter((m) => m.papel === "user")
        .map((m) => ({ ...m, estado: "erro", erro_codigo: "llm_indisponivel" }));
      servidor.use(
        http.get("*/v1/conversas/:id", () => HttpResponse.json({ ...conversa, mensagens: semResposta })),
      );
      noShell(<VindoDeUmEnvio id={ID_DEMO} />);
      const ouvidos = ouvirAnuncios();
      await screen.findByText(/O serviço de IA está indisponível no momento\./, NA_TELA);
      await waitFor(() => expect(ouvidos).toHaveLength(1));
      expect(ouvidos[0]).toMatch(/^O serviço de IA está indisponível no momento\./);
    });

    it("quem abre a conversa pela lista não tem o foco levado ao campo, nem ouve o que já estava lá", async () => {
      noShell(<TelaConversa id={ID_DEMO} />);
      const ouvidos = ouvirAnuncios();
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
      expect(campo()).not.toHaveFocus();
      expect(ouvidos).toEqual([]);
    });

    it("a chegada vale uma vez: abrir a mesma conversa de novo não leva o foco nem repete o anúncio", async () => {
      noShell(<VindoDeUmEnvio id={ID_DEMO} />);
      const ouvidos = ouvirAnuncios();
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
      expect(campo()).toHaveFocus();

      await teclado.click(screen.getByRole("button", { name: "Abrir pela lista" }));
      await screen.findByRole("heading", { level: 1, name: "Tipos de ativo por contribuinte" });
      expect(campo()).not.toHaveFocus();
      expect(ouvidos).toEqual(["Resposta recebida."]);
    });

    it.each([
      ["a resposta", ID_DEMO, "Tipos de ativo por contribuinte", /A ontologia tem 4 tipos de ativo/],
      ["a falha", ID_ERRO, "Pendências do dossiê CT-001", /O serviço de IA está indisponível no momento\./],
    ])(
      "quem foi para outra conversa no meio da ida não ouve %s ao abrir a primeira depois, nem perde o foco",
      async (_, id, titulo, desfecho) => {
        noShell(<VindoDeUmEnvio id={id} desvio={ID_ABSTENCAO} />);
        const ouvidos = ouvirAnuncios();
        await screen.findByRole("heading", { level: 1, name: "Cálculo do imposto devido" });
        expect(campo()).not.toHaveFocus();

        const naLista = screen.getByRole("button", { name: "Abrir pela lista" });
        await teclado.click(naLista);
        await screen.findByRole("heading", { level: 1, name: titulo });
        expect(await screen.findByText(desfecho, NA_TELA)).toBeInTheDocument();
        expect(naLista).toHaveFocus();
        expect(ouvidos).toEqual([]);
      },
    );
  });
});
