import { act, screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { conversaDeExemplo, conversasDeExemplo, ID_COMPARTILHADA, ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { TelaConversa } from "@/components/conversa/tela-conversa";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import { aplicarTitulo } from "@/lib/chat/cache";
import type { Conversador } from "@/lib/chat/conversador";
import { useConversador } from "@/lib/chat/provedor";
import {
  anotarPedidos,
  aviso,
  comAnimacaoDeSaida,
  controlarLargura,
  erro,
  linkDe,
  lista,
  nomes,
  opcoesDe,
  passar,
  segurar,
  semAviso,
  tela,
  usuario,
} from "@/test/barra";
import { COM_CPF, NOME_LEGIVEL, RASTRO_DO_CPF } from "@/test/cpf-no-nome";
import { NA_TELA, ouvirAnuncios, renderizar } from "@/test/render";
import { AGORA, handlers, servidor } from "@/test/servidor";

vi.mock("next/navigation", () => ({ useParams: () => ({}), useRouter: () => ({ push: vi.fn() }) }));
vi.mock(import("@/lib/api/cliente"), async (original) => ({ ...(await original()), irParaLogin: vi.fn() }));

const NOME = "Tipos de ativo por contribuinte";
const VIZINHA = "Cálculo do imposto devido";
const NAO_CONFIRMOU = "Não foi possível confirmar a exclusão. Tente de novo.";
/** O que se diz de uma conversa leva o nome dela, no aviso e no que o leitor de tela ouve. */
const de = (nome: string, texto: string) => `${texto} ${nome}`;
const DA_PARA_DESFAZER = "Conversa excluída. Dá para desfazer no fim da lista.";
const EXCLUIDA = de(NOME, DA_PARA_DESFAZER);
const RESTAURADA = "Conversa restaurada.";

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(AGORA);
  definirCsrf(CSRF_MOCK);
});

const dialogo = () => screen.getByRole("alertdialog", { name: "Excluir a conversa?" });
const excluirNoDialogo = () => within(dialogo()).getByRole("button", { name: "Excluir conversa" });
const EXCLUIR = `DELETE /api/v1/conversas/${ID_DEMO}`;
const RESTAURAR = `POST /api/v1/conversas/${ID_DEMO}/restaurar`;

async function pedirParaExcluir(nome = NOME) {
  await linkDe(nome);
  await usuario.click(opcoesDe(nome));
  await usuario.click(await screen.findByRole("menuitem", { name: "Excluir" }));
  // Por cima do menu do celular, o diálogo só aceita o ponteiro no desenho seguinte.
  await waitFor(() => expect(dialogo()).not.toHaveStyle({ pointerEvents: "none" }));
}
const botaoDoMenu = () => screen.getByRole("button", { name: "Abrir menu" });
const abrirMenu = () => usuario.click(botaoDoMenu());
/** Exclui pelo mouse e espera o diálogo sair. */
async function excluir(nome = NOME) {
  await pedirParaExcluir(nome);
  await usuario.click(excluirNoDialogo());
  await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
}
/** Exclui sem o mouse, que continua onde estava. */
async function excluirPeloTeclado(nome: string) {
  const link = await linkDe(nome);
  act(() => link.focus());
  await usuario.tab();
  await usuario.keyboard("{Enter}");
  await usuario.keyboard("{End}");
  await waitFor(() => expect(screen.getByRole("menuitem", { name: "Excluir" })).toHaveFocus());
  await usuario.keyboard("{Enter}");
  await waitFor(() => expect(within(dialogo()).getByRole("button", { name: "Voltar" })).toHaveFocus());
  await usuario.tab();
  await usuario.keyboard("{Enter}");
  await waitFor(() => expect(aviso(nome)).toHaveFocus());
}

describe("excluir a conversa", () => {
  // O primeiro do arquivo também desenha a primeira tela, o que demora: com a máquina cheia, chegou a 4,2 s.
  it("pelo teclado: confirma, o foco vai para o aviso, e desfazer traz a conversa de volta ao lugar", async () => {
    const pedidos = anotarPedidos();
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    (await linkDe(NOME)).focus();
    const antes = nomes();
    await usuario.tab();
    await usuario.keyboard("{Enter}");
    await usuario.keyboard("{End}");
    expect(screen.getByRole("menuitem", { name: "Excluir" })).toHaveFocus();
    await usuario.keyboard("{Enter}");
    await waitFor(() => expect(within(dialogo()).getByRole("button", { name: "Voltar" })).toHaveFocus());
    expect(dialogo()).toHaveAccessibleDescription(
      `“${NOME}” sai da lista. Dá para desfazer logo em seguida; depois, não.`,
    );
    await usuario.tab();
    expect(excluirNoDialogo()).toHaveFocus();
    await usuario.keyboard("{Enter}");

    // No aviso, e não no botão: um Enter a mais não desfaz.
    await waitFor(() => expect(aviso()).toHaveFocus());
    expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa excluída."));
    await usuario.keyboard("{Enter}");
    expect(nomes()).toEqual(antes.filter((nome) => nome !== NOME));
    expect(pedidos).toEqual([EXCLUIR]);

    await usuario.tab();
    expect(screen.getByRole("button", { name: "Desfazer" })).toHaveFocus();
    await usuario.keyboard("{Enter}");
    await waitFor(async () => expect(await linkDe(NOME)).toHaveFocus());
    expect(nomes()).toEqual(antes);
    semAviso();
    expect(pedidos).toEqual([EXCLUIR, RESTAURAR]);
    expect(ouvidos).toEqual([de(NOME, RESTAURADA)]);
  }, 15_000);

  it("desistir não pede nada, e o foco volta ao botão de opções", async () => {
    const pedidos = anotarPedidos();
    renderizar(tela());
    await pedirParaExcluir();
    await usuario.keyboard("{Escape}");
    await waitFor(() => expect(opcoesDe(NOME)).toHaveFocus());
    await pedirParaExcluir();
    await usuario.click(within(dialogo()).getByRole("button", { name: "Voltar" }));
    await waitFor(() => expect(opcoesDe(NOME)).toHaveFocus());
    expect(pedidos).toEqual([]);
  });

  describe("enquanto a confirmação sai da tela, uma tecla a mais não responde de novo", () => {
    /** Abre a confirmação e leva o foco ao botão que exclui. */
    async function comOFocoEmExcluir() {
      const terminar = comAnimacaoDeSaida("[data-confirmacao]");
      const pedidos = anotarPedidos();
      renderizar(tela());
      await pedirParaExcluir();
      act(() => excluirNoDialogo().focus());
      return { pedidos, terminar };
    }

    it.each(["{Enter}", " "])("Esc e depois a tecla %j: nada é excluído", async (tecla) => {
      const { pedidos, terminar } = await comOFocoEmExcluir();
      await usuario.keyboard("{Escape}");
      expect(dialogo()).toHaveAttribute("data-state", "closed");
      expect(excluirNoDialogo()).toHaveFocus();
      await usuario.keyboard(tecla);
      await passar(100);
      terminar();
      await waitFor(() => expect(opcoesDe(NOME)).toHaveFocus());
      expect(pedidos).toEqual([]);
      expect(await linkDe(NOME)).toBeInTheDocument();
    });

    it("Voltar e depois um clique em Excluir: nada é excluído", async () => {
      const { pedidos, terminar } = await comOFocoEmExcluir();
      await usuario.click(within(dialogo()).getByRole("button", { name: "Voltar" }));
      await usuario.click(excluirNoDialogo());
      await passar(100);
      terminar();
      expect(pedidos).toEqual([]);
    });

    it("Enter com a exclusão já feita: a API recebe um pedido só", async () => {
      const { pedidos, terminar } = await comOFocoEmExcluir();
      await usuario.keyboard("{Enter}");
      await waitFor(() => expect(dialogo()).toHaveAttribute("data-state", "closed"));
      await usuario.keyboard("{Enter}{Escape}{Enter}");
      await passar(100);
      terminar();
      await waitFor(() => expect(aviso()).toHaveFocus());
      expect(pedidos).toEqual([EXCLUIR]);
      expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa excluída."));
    });

    it("depois de uma falha, a pergunta continua aberta e aceita outra resposta", async () => {
      servidor.use(http.delete("*/v1/conversas/:id", () => erro(502, "api_indisponivel"), { once: true }));
      const { pedidos, terminar } = await comOFocoEmExcluir();
      await usuario.keyboard("{Enter}");
      await within(dialogo()).findByText(NAO_CONFIRMOU);
      expect(dialogo()).toHaveAttribute("data-state", "open");
      await usuario.keyboard("{Enter}");
      await waitFor(() => expect(dialogo()).toHaveAttribute("data-state", "closed"));
      terminar();
      expect(pedidos).toEqual([EXCLUIR, EXCLUIR]);
    });
  });

  it("ela muda de grupo com a confirmação aberta: desistir leva ao botão de opções no grupo novo", async () => {
    const { queryClient } = renderizar(tela());
    await pedirParaExcluir();
    const ontem = new Date(AGORA.getTime() - 24 * 3_600_000).toISOString();
    const itens = conversasDeExemplo(AGORA).filter(({ arquivada }) => !arquivada);
    itens.find(({ id }) => id === ID_DEMO)!.atualizada_em = ontem;
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
    await act(() => queryClient.refetchQueries({ queryKey: chaves.lista(false) }));
    await usuario.click(within(dialogo()).getByRole("button", { name: "Voltar" }));
    const deOntem = within(await screen.findByRole("region", { name: "Ontem" }));
    await waitFor(() => expect(deOntem.getByRole("button", { name: `Opções de ${NOME}` })).toHaveFocus());
  });

  it("o título que chega com a confirmação aberta é o do aviso e o do que se ouve", async () => {
    const { queryClient } = renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await pedirParaExcluir();
    const NOVO = "Tipos de ativo e quem os declara";
    act(() => aplicarTitulo(queryClient, ID_DEMO, NOVO, false));
    await usuario.click(excluirNoDialogo());
    await waitFor(() => expect(ouvidos).toEqual([de(NOVO, DA_PARA_DESFAZER)]));
    expect(aviso()).toHaveAccessibleName(de(NOVO, "Conversa excluída."));
  });

  it("pelo mouse: o foco fica na lista, e o leitor de tela ouve que dá para desfazer", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await excluir();
    await waitFor(() => expect(ouvidos).toEqual([EXCLUIDA]));
    expect(lista()).toHaveFocus();
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await linkDe(NOME)).toBeInTheDocument();
    await waitFor(() => expect(ouvidos).toEqual([EXCLUIDA, de(NOME, RESTAURADA)]));
  });

  it("a conversa compartilhada avisa que o link também cai", async () => {
    const compartilhada = conversasDeExemplo(AGORA).find((c) => c.id === ID_COMPARTILHADA)!;
    renderizar(tela());
    await pedirParaExcluir(compartilhada.titulo);
    expect(dialogo()).toHaveAccessibleDescription(/sai da lista, e o link público dela deixa de abrir\. Dá/);
  });

  it.each(COM_CPF)(
    "o CPF %s no nome não aparece na pergunta, no aviso nem no que se ouve",
    async (_, titulo) => {
      const itens = [{ ...conversasDeExemplo(AGORA)[0]!, titulo }];
      servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
      renderizar(tela());
      await pedirParaExcluir(NOME_LEGIVEL);
      expect(dialogo()).toHaveAccessibleDescription(
        `“${NOME_LEGIVEL}” sai da lista. Dá para desfazer logo em seguida; depois, não.`,
      );
      expect(document.body.innerHTML).not.toMatch(RASTRO_DO_CPF);
      const ouvidos = ouvirAnuncios();
      await usuario.click(excluirNoDialogo());
      expect(await screen.findByRole("group")).toHaveAccessibleName(de(NOME_LEGIVEL, "Conversa excluída."));
      expect(document.body.innerHTML).not.toMatch(RASTRO_DO_CPF);
      await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
      await waitFor(() =>
        expect(ouvidos).toEqual([DA_PARA_DESFAZER, RESTAURADA].map((texto) => de(NOME_LEGIVEL, texto))),
      );
    },
  );

  it("a lista só muda com a resposta, e até lá não dá para repetir nem fechar", async () => {
    const pedidos = anotarPedidos();
    const soltar = segurar("delete", "*/v1/conversas/:id");
    renderizar(tela());
    await pedirParaExcluir();
    const confirmar = excluirNoDialogo();
    await usuario.dblClick(confirmar);
    expect(confirmar).toHaveTextContent("Excluindo…");
    expect(confirmar).toHaveAttribute("aria-busy", "true");
    expect(within(dialogo()).getByRole("button", { name: "Voltar" })).toBeDisabled();
    await usuario.keyboard("{Escape}");
    expect(dialogo()).toBeInTheDocument();
    soltar();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(nomes()).not.toContain(NOME);
    expect(pedidos).toEqual([EXCLUIR]);
  });

  it("sem confirmação, o diálogo diz a cada tentativa e espera; a que já não existe conta como excluída", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await pedirParaExcluir();
    servidor.use(http.delete("*/v1/conversas/:id", () => erro(502, "api_indisponivel")));
    const soltar = segurar("delete", "*/v1/conversas/:id");
    // Dois cliques são uma tentativa só, mesmo antes de a tela mudar.
    const confirmar = excluirNoDialogo();
    act(() => {
      confirmar.click();
      confirmar.click();
    });
    soltar();
    expect(await within(dialogo()).findByText(NAO_CONFIRMOU)).toBeVisible();
    await waitFor(() => expect(ouvidos).toEqual([NAO_CONFIRMOU]));
    await usuario.click(excluirNoDialogo());
    await waitFor(() => expect(ouvidos).toEqual([NAO_CONFIRMOU, NAO_CONFIRMOU]));
    expect(await within(dialogo()).findByText(NAO_CONFIRMOU)).toBeVisible();
    expect(excluirNoDialogo()).toHaveAccessibleDescription(NAO_CONFIRMOU);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(excluirNoDialogo()).toHaveFocus();
    expect(within(dialogo()).getByRole("button", { name: "Voltar" })).toBeEnabled();

    servidor.use(http.delete("*/v1/conversas/:id", () => erro(404, "conversa_nao_encontrada")));
    await usuario.click(excluirNoDialogo());
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(aviso()).toHaveAccessibleName(de(NOME, "Conversa excluída."));
    expect(screen.getByRole("button", { name: "Desfazer" })).toBeInTheDocument();
  });

  it("a exclusão que se perdeu no caminho aparece na releitura, e o foco não se perde ao voltar", async () => {
    const itens = conversasDeExemplo(AGORA).filter((c) => !c.arquivada);
    let excluida = false;
    servidor.use(
      http.delete("*/v1/conversas/:id", () => {
        excluida = true;
        return HttpResponse.error();
      }),
      http.get("*/v1/conversas", () =>
        HttpResponse.json({
          itens: excluida ? itens.filter((c) => c.titulo !== NOME) : itens,
          proximo_cursor: null,
        }),
      ),
    );
    renderizar(tela());
    await pedirParaExcluir();
    await usuario.click(excluirNoDialogo());
    await within(dialogo()).findByText(NAO_CONFIRMOU, NA_TELA);
    await waitFor(() => expect(document.querySelector(`a[href="/conversas/${ID_DEMO}"]`)).toBeNull());
    await usuario.click(within(dialogo()).getByRole("button", { name: "Voltar" }));
    await waitFor(() => expect(lista()).toHaveFocus());
  });

  describe("a janela muda de largura com o pedido em curso, e a confirmação continua aberta", () => {
    /** Confirma a exclusão de um lado, muda a largura e só então deixa a API responder. */
    async function confirmarEMudar(para: "larga" | "estreita", confirmar: () => Promise<void>) {
      const largura = controlarLargura();
      if (para === "larga") largura(false);
      renderizar(tela());
      if (para === "larga") await abrirMenu();
      const ouvidos = ouvirAnuncios();
      await pedirParaExcluir();
      const soltar = segurar("delete", "*/v1/conversas/:id");
      await confirmar();
      largura(para === "larga");
      expect(within(dialogo()).getByRole("button", { name: "Excluindo…" })).toBeInTheDocument();
      soltar();
      return ouvidos;
    }
    const peloMouse = () => usuario.click(excluirNoDialogo());
    const peloTeclado = async () => {
      act(() => excluirNoDialogo().focus());
      await usuario.keyboard("{Enter}");
    };

    it("do menu para a barra: o desfazer está nela, e o foco também", async () => {
      const ouvidos = await confirmarEMudar("larga", peloMouse);
      await waitFor(() => expect(ouvidos).toEqual([EXCLUIDA]));
      expect(lista()).toHaveFocus();
      await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
      expect(await linkDe(NOME)).toHaveFocus();
    });

    it("pelo teclado, o foco vai para o aviso da barra", async () => {
      const ouvidos = await confirmarEMudar("larga", peloTeclado);
      await waitFor(() => expect(aviso()).toHaveFocus());
      expect(ouvidos).toEqual([]);
    });

    it("a falha aparece nela, e desistir leva à linha da conversa na barra", async () => {
      servidor.use(http.delete("*/v1/conversas/:id", () => erro(502, "api_indisponivel")));
      const ouvidos = await confirmarEMudar("larga", peloMouse);
      await waitFor(() => expect(excluirNoDialogo()).toHaveAccessibleDescription(NAO_CONFIRMOU));
      expect(ouvidos).toEqual([NAO_CONFIRMOU]);
      await usuario.click(within(dialogo()).getByRole("button", { name: "Voltar" }));
      await waitFor(() => expect(opcoesDe(NOME)).toHaveFocus());
    });

    it("da barra para o menu fechado: sem o aviso à vista, a exclusão é dita, e o menu oferece o desfazer", async () => {
      const ouvidos = await confirmarEMudar("estreita", peloTeclado);
      await waitFor(() => expect(ouvidos).toEqual([EXCLUIDA]));
      expect(botaoDoMenu()).toHaveFocus();
      semAviso();
      await abrirMenu();
      await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
      expect(await linkDe(NOME)).toHaveFocus();
    });
  });

  it("a janela estreita com a pergunta aberta: desistir leva ao botão que abre a lista", async () => {
    const largura = controlarLargura();
    renderizar(tela());
    await pedirParaExcluir();
    largura(false);
    await usuario.keyboard("{Escape}");
    await waitFor(() => expect(botaoDoMenu()).toHaveFocus());
  });

  it("sessão vencida leva ao login", async () => {
    servidor.use(http.delete("*/v1/conversas/:id", () => erro(401, "sessao_necessaria")));
    renderizar(tela());
    await pedirParaExcluir();
    await usuario.click(excluirNoDialogo());
    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
    // Até o login abrir, nada na tela diz que deu certo.
    await passar(50);
    expect(within(dialogo()).getByRole("button", { name: "Excluindo…" })).toBeInTheDocument();
    semAviso();
  });

  it("uma leitura da lista que começou antes não traz a conversa de volta", async () => {
    const { queryClient } = renderizar(tela());
    await linkDe(NOME);
    const itens = conversasDeExemplo(AGORA).filter((c) => !c.arquivada);
    let responder = () => {};
    servidor.use(
      http.get("*/v1/conversas", async () => {
        await new Promise<void>((resolver) => (responder = resolver));
        return HttpResponse.json({ itens, proximo_cursor: null });
      }),
    );
    void queryClient.invalidateQueries({ queryKey: chaves.lista(false) });
    await excluir();
    responder();
    await waitFor(() => expect(queryClient.isFetching({ queryKey: chaves.lista(false) })).toBe(0));
    expect(nomes()).toContain(VIZINHA);
    expect(nomes()).not.toContain(NOME);
  });
});

describe("o aviso com o desfazer", () => {
  it("fica 5 s, e a lista é relida quando ele sai", async () => {
    const { queryClient } = renderizar(tela());
    await excluir();
    const lidaEm = () => queryClient.getQueryState(chaves.lista(false))!.dataUpdateCount;
    const antes = lidaEm();
    await passar(4_500);
    expect(aviso()).toBeInTheDocument();
    expect(lidaEm()).toBe(antes);
    await passar(1_000);
    semAviso();
    await waitFor(() => expect(lidaEm()).toBe(antes + 1));
    expect(nomes()).not.toContain(NOME);
  });

  it("espera quem está com o ponteiro ou com o foco nele", async () => {
    renderizar(tela());
    await excluir();
    await usuario.hover(aviso());
    await passar(10_000);
    act(() => screen.getByRole("button", { name: "Desfazer" }).focus());
    await usuario.unhover(aviso());
    await passar(10_000);
    expect(aviso()).toBeInTheDocument();
    act(() => opcoesDe(VIZINHA).focus());
    await passar(4_500);
    expect(aviso()).toBeInTheDocument();
    await passar(1_000);
    semAviso();
  });

  it("o ponteiro que estava no aviso de uma não segura o da seguinte", async () => {
    renderizar(tela());
    await excluir();
    // O aviso sai de baixo do ponteiro, e o navegador não diz que ele saiu.
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    await waitFor(semAviso);
    await excluir(VIZINHA);
    await passar(5_500);
    semAviso();
  });

  it("quem foi para outro lugar enquanto ela voltava continua lá", async () => {
    renderizar(tela());
    await excluir();
    const soltar = segurar("post", "*/v1/conversas/:id/restaurar");
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    act(() => opcoesDe(VIZINHA).focus());
    soltar();
    await linkDe(NOME);
    await waitFor(semAviso);
    expect(opcoesDe(VIZINHA)).toHaveFocus();
  });

  it.each([
    ["o navegador ainda não tirou o foco dele", () => undefined],
    [
      "o navegador já tirou o foco dele",
      // O jsdom não tem `checkVisibility`.
      () => {
        Object.assign(lista().nextElementSibling!, { checkVisibility: () => false });
        aviso().blur();
      },
    ],
  ])("a barra some com o aviso em foco, e %s: vai para o botão que abre a lista", async (_, antes) => {
    const largura = controlarLargura();
    renderizar(tela());
    await excluir();
    act(() => aviso().focus());
    act(antes);
    largura(false);
    semAviso();
    expect(botaoDoMenu()).toHaveFocus();
    await abrirMenu();
    expect(screen.getByRole("button", { name: "Desfazer" })).toBeInTheDocument();
  });

  it("a barra some, e quem já tinha saído do aviso não é levado a lugar nenhum", async () => {
    const largura = controlarLargura();
    renderizar(tela({ conversa: <TelaConversa id={ID_DEMO} /> }));
    await screen.findByRole("textbox", { name: "Pergunta" });
    await excluir(VIZINHA);
    act(() => aviso().focus());
    await usuario.click(screen.getByRole("textbox", { name: "Pergunta" }));
    largura(false);
    expect(screen.getByRole("textbox", { name: "Pergunta" })).toHaveFocus();
  });

  it("Esc fecha, e o foco volta para a lista", async () => {
    renderizar(tela());
    await excluir();
    act(() => aviso().focus());
    await usuario.keyboard("{Escape}");
    await waitFor(semAviso);
    expect(lista()).toHaveFocus();
  });

  it("Esc com o desfazer no ar: a pessoa sai dele, e o ponteiro parado ainda o segura", async () => {
    renderizar(tela());
    await excluir();
    const semResposta = () => erro(503, "api_indisponivel");
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", semResposta),
      http.get("*/v1/conversas/:id", semResposta),
    );
    const soltar = segurar("post", "*/v1/conversas/:id/restaurar");
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    await usuario.keyboard("{Escape}");
    expect(aviso()).toBeInTheDocument();
    expect(lista()).toHaveFocus();
    soltar();
    await screen.findByRole("button", { name: "Tentar de novo" });
    await passar(10_000);
    expect(aviso()).toBeInTheDocument();
    await usuario.unhover(aviso());
    await passar(5_500);
    semAviso();
  });

  it("depois do prazo da API, diz que não dá mais, e o mesmo botão fecha", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await excluir();
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", () => erro(404, "conversa_nao_encontrada")),
      http.get("*/v1/conversas/:id", () => erro(404, "conversa_nao_encontrada")),
    );
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    const fechar = await screen.findByRole("button", { name: "Fechar" });
    expect(aviso()).toHaveAccessibleName(de(NOME, "Não dá mais para desfazer."));
    expect(ouvidos.at(-1)).toBe(de(NOME, "Não dá mais para desfazer."));
    expect(fechar).toHaveFocus();
    await usuario.keyboard("{Enter}");
    await waitFor(semAviso);
    expect(lista()).toHaveFocus();
    expect(nomes()).not.toContain(NOME);
  });

  it("o aviso de que é tarde também fica 5 s, mesmo com o prazo da API vencido", async () => {
    renderizar(tela());
    await excluir();
    await usuario.hover(aviso());
    await passar(31_000);
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", () => erro(404, "conversa_nao_encontrada")),
      http.get("*/v1/conversas/:id", () => erro(404, "conversa_nao_encontrada")),
    );
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    await screen.findByRole("button", { name: "Fechar" });
    await usuario.unhover(aviso());
    act(() => opcoesDe(VIZINHA).focus());
    await passar(4_500);
    expect(aviso()).toBeInTheDocument();
    await passar(1_000);
    semAviso();
  });

  it("o desfazer cuja resposta se perdeu, mas que foi feito, traz a conversa de volta", async () => {
    renderizar(tela());
    await excluir();
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", () => HttpResponse.error()),
      http.get("*/v1/conversas/:id", () => HttpResponse.json(conversaDeExemplo(ID_DEMO, AGORA))),
    );
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await linkDe(NOME)).toHaveFocus();
    semAviso();
  });

  it("a lista foi relida sem ela: desfazer a devolve ao lugar na hora, e outra leitura antiga não a tira", async () => {
    const { queryClient } = renderizar(tela());
    await linkDe(NOME);
    const antes = nomes();
    await excluir();
    // Outra coisa pede a releitura: a API já responde sem ela.
    await act(() => queryClient.invalidateQueries({ queryKey: chaves.lista(false) }));
    const semEla = queryClient.getQueryData<{ pages: { itens: { id: string }[] }[] }>(chaves.lista(false))!;
    expect(semEla.pages[0]!.itens.some(({ id }) => id === ID_DEMO)).toBe(false);
    // E mais uma leitura, também de antes do desfazer, ainda está a caminho.
    let responder = () => {};
    servidor.use(
      http.get(
        "*/v1/conversas",
        async () => {
          await new Promise<void>((resolver) => (responder = resolver));
          return HttpResponse.json(semEla.pages[0]);
        },
        { once: true },
      ),
    );
    void queryClient.invalidateQueries({ queryKey: chaves.lista(false) });
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await linkDe(NOME)).toHaveFocus();
    expect(nomes()).toEqual(antes);

    responder();
    await waitFor(() => expect(queryClient.isFetching({ queryKey: chaves.lista(false) })).toBe(0));
    expect(nomes()).toEqual(antes);
    // É a mesma linha: ela não saiu e voltou, e o foco continua nela.
    expect(await linkDe(NOME)).toHaveFocus();
  });

  describe("sem saber se ela voltou", () => {
    const EM_DUVIDA = de(NOME, "Não foi possível confirmar a volta.");
    const semResposta = () => erro(503, "api_indisponivel");
    const naoAchou = () => erro(404, "conversa_nao_encontrada");
    const existe = () => HttpResponse.json(conversaDeExemplo(ID_DEMO, AGORA));
    const aoLer = (responder: () => Response) =>
      servidor.use(http.get("*/v1/conversas/:id", responder), http.get("*/v1/conversas", semResposta));

    /** Exclui a conversa aberta na tela, e a API não responde ao desfazer nem às leituras seguintes. */
    async function emDuvida() {
      renderizar(tela({ conversa: <TelaConversa id={ID_DEMO} /> }));
      const ouvidos = ouvirAnuncios();
      await excluir();
      servidor.use(http.post("*/v1/conversas/:id/restaurar", semResposta));
      aoLer(semResposta);
      await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
      const repetir = await screen.findByRole("button", { name: "Tentar de novo" });
      expect(aviso()).toHaveAccessibleName(EM_DUVIDA);
      expect(ouvidos).toEqual([EXCLUIDA, EM_DUVIDA]);
      expect(repetir).toHaveFocus();
      return ouvidos;
    }
    function continuaExcluida() {
      expect(nomes()).not.toContain(NOME);
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Conversa excluída");
      expect(screen.queryByRole("textbox", { name: "Pergunta" })).not.toBeInTheDocument();
    }

    it("fechar o aviso não traz de volta o que se via antes; a primeira resposta da API decide", async () => {
      const ouvidos = await emDuvida();
      await usuario.keyboard("{Escape}");
      await waitFor(semAviso);
      expect(lista()).toHaveFocus();
      await passar(20_000);
      continuaExcluida();
      aoLer(naoAchou);
      await passar(31_000);
      continuaExcluida();
      expect(ouvidos).toEqual([EXCLUIDA, EM_DUVIDA]);
    });

    it("ela tinha voltado, e só a resposta se perdeu: reaparece quando a API confirma", async () => {
      await emDuvida();
      await usuario.unhover(aviso());
      act(() => opcoesDe(VIZINHA).focus());
      await passar(6_000);
      semAviso();
      continuaExcluida();
      aoLer(existe);
      await passar(31_000);
      expect(await linkDe(NOME)).toBeInTheDocument();
      expect(screen.getByRole("heading", { level: 1, name: NOME })).toBeInTheDocument();
      expect(opcoesDe(VIZINHA)).toHaveFocus();
    });

    it("com a pessoa no aviso quando a API confirma: ela ouve, e o foco vai para a conversa", async () => {
      const ouvidos = await emDuvida();
      await passar(20_000);
      aoLer(existe);
      await passar(31_000);
      await waitFor(semAviso);
      expect(await linkDe(NOME)).toHaveFocus();
      await waitFor(() => expect(ouvidos).toEqual([EXCLUIDA, EM_DUVIDA, de(NOME, RESTAURADA)]));
    });

    it("com a pessoa no aviso quando a API diz que não: o aviso muda, e o mesmo botão fecha", async () => {
      const ouvidos = await emDuvida();
      aoLer(naoAchou);
      await passar(31_000);
      const fechar = screen.getByRole("button", { name: "Fechar" });
      expect(aviso()).toHaveAccessibleName(de(NOME, "Não dá mais para desfazer."));
      expect(fechar).toHaveFocus();
      expect(ouvidos).toEqual([EXCLUIDA, EM_DUVIDA, de(NOME, "Não dá mais para desfazer.")]);
      await usuario.keyboard("{Enter}");
      await waitFor(semAviso);
      expect(lista()).toHaveFocus();
      continuaExcluida();
    });

    it("a sessão que venceu nesse meio tempo leva ao login, sem oferecer de novo", async () => {
      renderizar(tela());
      const ouvidos = ouvirAnuncios();
      await excluir();
      servidor.use(http.post("*/v1/conversas/:id/restaurar", semResposta));
      aoLer(() => erro(401, "sessao_necessaria"));
      await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
      await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
      await passar(50);
      expect(screen.getByRole("button", { name: "Desfazendo…" })).toBeInTheDocument();
      expect(ouvidos).toEqual([EXCLUIDA]);
    });
  });

  describe("uma exclusão depois da outra", () => {
    const naOrdem = () => screen.queryAllByRole("group").map((um) => um.dataset.aviso);
    const ID_VIZINHA = conversasDeExemplo(AGORA).find(({ titulo }) => titulo === VIZINHA)!.id;
    const desfazer = (nome: string) => within(aviso(nome)).getByRole("button", { name: "Desfazer" });
    async function excluirAsDuas() {
      renderizar(tela());
      const ouvidos = ouvirAnuncios();
      await excluir();
      await excluir(VIZINHA);
      return ouvidos;
    }

    it("cada uma tem o seu aviso, o mais novo em cima, e desfazer uma não mexe na outra", async () => {
      await excluirAsDuas();
      expect(naOrdem()).toEqual([ID_VIZINHA, ID_DEMO]);
      await usuario.click(desfazer(NOME));
      expect(await linkDe(NOME)).toHaveFocus();
      expect(nomes()).not.toContain(VIZINHA);
      await waitFor(() => expect(naOrdem()).toEqual([ID_VIZINHA]));
      await usuario.click(desfazer(VIZINHA));
      expect(await linkDe(VIZINHA)).toHaveFocus();
      semAviso();
    });

    it.each([
      ["o ponteiro", () => usuario.hover(aviso(VIZINHA)), () => usuario.unhover(aviso(VIZINHA))],
      [
        "o foco",
        () => act(() => aviso(VIZINHA).focus()),
        () => act(() => opcoesDe("Doações entre familiares").focus()),
      ],
    ])("com %s em um, nenhum some; depois, os dois em 5 s", async (_, entrar, sair) => {
      await excluirAsDuas();
      await entrar();
      await passar(10_000);
      expect(naOrdem()).toEqual([ID_VIZINHA, ID_DEMO]);
      await sair();
      await passar(4_500);
      expect(naOrdem()).toEqual([ID_VIZINHA, ID_DEMO]);
      await passar(1_000);
      semAviso();
    });

    describe("cada aviso fica no mesmo lugar enquanto está na tela", () => {
      const TERCEIRA = "Pendências do dossiê CT-001";
      const QUARTA = "Documentos exigidos para imóvel";
      const idDa = (nome: string) => conversasDeExemplo(AGORA).find(({ titulo }) => titulo === nome)!.id;
      const pilha = () => [...lista().nextElementSibling!.children];
      /** De cima para baixo, o nome no aviso de cada lugar. `null`: o lugar está vazio. */
      const lugares = () =>
        pilha().map((lugar) => {
          const aqui = lugar.querySelector<HTMLElement>("[data-aviso]")?.dataset.aviso;
          return [NOME, VIZINHA, TERCEIRA, QUARTA].find((nome) => idDa(nome) === aqui) ?? null;
        });

      it("o de quem sai fica vazio, sem ação, e com a pessoa ali quem entra vai para cima", async () => {
        await excluirAsDuas();
        await usuario.click(desfazer(NOME));
        await linkDe(NOME);
        expect(lugares()).toEqual([VIZINHA, null]);
        expect(pilha()[1]!.querySelector("[inert]")).toContainElement(pilha()[1]!.querySelector("button"));
        expect(screen.getAllByRole("button", { name: "Desfazer" })).toHaveLength(1);
        await excluirPeloTeclado(TERCEIRA);
        expect(lugares()).toEqual([TERCEIRA, VIZINHA, null]);
      });

      it("sem a pessoa ali, quem entra ocupa o vazio mais baixo; sem vazio, vai para cima", async () => {
        await excluirAsDuas();
        await excluir(TERCEIRA);
        for (const nome of [NOME, VIZINHA]) {
          await usuario.click(desfazer(nome));
          await linkDe(nome);
        }
        expect(lugares()).toEqual([TERCEIRA, null, null]);
        await excluir(VIZINHA);
        expect(lugares()).toEqual([TERCEIRA, null, VIZINHA]);
        await excluir(NOME);
        expect(lugares()).toEqual([TERCEIRA, NOME, VIZINHA]);
        await excluir(QUARTA);
        expect(lugares()).toEqual([QUARTA, TERCEIRA, NOME, VIZINHA]);
      });

      it("os vazios acabam juntos, quando não há mais aviso nem a pessoa ali", async () => {
        await excluirAsDuas();
        for (const nome of [VIZINHA, NOME]) {
          await usuario.click(desfazer(nome));
          expect(await linkDe(nome)).toHaveFocus();
        }
        semAviso();
        expect(lugares()).toEqual([null, null]);
        await usuario.hover(opcoesDe(VIZINHA));
        await waitFor(() => expect(lugares()).toEqual([]));
      });

      it("a que voltou e saiu de novo tem outro aviso, e o lugar vazio dela não o fecha", async () => {
        await excluirAsDuas();
        await usuario.click(desfazer(NOME));
        await linkDe(NOME);
        await passar(25_000);
        await excluirPeloTeclado(NOME);
        expect(lugares()).toEqual([NOME, VIZINHA, null]);
        await usuario.hover(opcoesDe(TERCEIRA));
        act(() => opcoesDe(TERCEIRA).focus());
        // O prazo da primeira vez vence aqui.
        await passar(4_700);
        expect(lugares()[0]).toBe(NOME);
        await passar(1_000);
        semAviso();
      });
    });

    it("Esc fecha só aquele em que a pessoa está", async () => {
      await excluirAsDuas();
      act(() => desfazer(VIZINHA).focus());
      await usuario.keyboard("{Escape}");
      await waitFor(() => expect(naOrdem()).toEqual([ID_DEMO]));
      expect(lista()).toHaveFocus();
    });

    it("pelo teclado, o foco vai para o aviso da que acabou de sair", async () => {
      renderizar(tela());
      await excluir();
      await pedirParaExcluir(VIZINHA);
      act(() => excluirNoDialogo().focus());
      await usuario.keyboard("{Enter}");
      await waitFor(() => expect(aviso(VIZINHA)).toHaveFocus());
      expect(naOrdem()).toEqual([ID_VIZINHA, ID_DEMO]);
    });

    describe("a primeira tem resposta com a pessoa no aviso da segunda, e ela continua nele", () => {
      it.each([
        ["com o foco no aviso", () => act(() => aviso(VIZINHA).focus())],
        ["com o foco no Desfazer", () => act(() => desfazer(VIZINHA).focus())],
        ["com o ponteiro parado", () => usuario.hover(aviso(VIZINHA))],
      ])("%s", async (_, irAoAviso) => {
        renderizar(tela());
        const ouvidos = ouvirAnuncios();
        await excluir();
        const soltar = segurar("post", "*/v1/conversas/:id/restaurar");
        await usuario.click(desfazer(NOME));
        await excluir(VIZINHA);
        await irAoAviso();
        const comFoco = document.activeElement;
        soltar();
        await linkDe(NOME);
        await waitFor(() =>
          expect(ouvidos).toEqual([EXCLUIDA, de(VIZINHA, DA_PARA_DESFAZER), de(NOME, RESTAURADA)]),
        );
        await waitFor(() => expect(naOrdem()).toEqual([ID_VIZINHA]));
        expect(comFoco).toHaveFocus();
        await passar(10_000);
        expect(comFoco).toHaveFocus();
        act(() => desfazer(VIZINHA).focus());
        await usuario.keyboard("{Enter}");
        expect(await linkDe(VIZINHA)).toHaveFocus();
        await waitFor(() => expect(ouvidos).toHaveLength(4));
        expect(ouvidos[3]).toBe(de(VIZINHA, RESTAURADA));
      });

      it.each([
        ["não volta mais", 404, "conversa_nao_encontrada", "Não dá mais para desfazer.", "Fechar"],
        [
          "pode ter voltado",
          503,
          "api_indisponivel",
          "Não foi possível confirmar a volta.",
          "Tentar de novo",
        ],
      ])("ela %s: o aviso dela diz, com o nome", async (...caso) => {
        const [, status, codigo, texto, acao] = caso;
        renderizar(tela());
        const ouvidos = ouvirAnuncios();
        await excluir();
        const recusar = () => erro(status, codigo);
        servidor.use(
          http.post("*/v1/conversas/:id/restaurar", recusar),
          http.get("*/v1/conversas/:id", recusar),
        );
        const soltar = segurar("post", "*/v1/conversas/:id/restaurar");
        await usuario.click(desfazer(NOME));
        await excluir(VIZINHA);
        act(() => desfazer(VIZINHA).focus());
        soltar();
        await waitFor(() =>
          expect(ouvidos).toEqual([EXCLUIDA, de(VIZINHA, DA_PARA_DESFAZER), de(NOME, texto)]),
        );
        expect(aviso(NOME)).toHaveAccessibleName(de(NOME, texto));
        expect(within(aviso(NOME)).getByRole("button", { name: acao })).toBeInTheDocument();
        await passar(10_000);
        expect(desfazer(VIZINHA)).toHaveFocus();
      });
    });
  });

  it("a janela alarga com o desfazer no ar: quem foi ao aviso da barra chega à conversa que voltou", async () => {
    const largura = controlarLargura();
    largura(false);
    renderizar(tela());
    await abrirMenu();
    await excluir();
    const soltar = segurar("post", "*/v1/conversas/:id/restaurar");
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    largura(true);
    // A gaveta, ao sair, devolve o foco a quem a abriu, e só depois a pessoa vai ao aviso.
    await waitFor(() => expect(botaoDoMenu()).toHaveFocus());
    const desfazendo = screen.getByRole("button", { name: "Desfazendo…" });
    expect(desfazendo).toHaveAttribute("aria-busy", "true");
    act(() => desfazendo.focus());
    soltar();
    await waitFor(semAviso);
    expect(await linkDe(NOME)).toHaveFocus();
  });

  it("o menu que fecha e reabre em tempo ainda oferece o desfazer; depois do prazo, não", async () => {
    controlarLargura()(false);
    renderizar(tela());
    const fecharMenu = () => usuario.click(screen.getByRole("button", { name: "Fechar menu" }));
    await abrirMenu();
    await excluir();
    expect(lista()).toHaveFocus();
    await fecharMenu();
    semAviso();
    await passar(20_000);
    await abrirMenu();
    expect(screen.getByRole("button", { name: "Desfazer" })).toBeInTheDocument();
    await fecharMenu();
    await passar(10_001);
    await abrirMenu();
    await passar(1);
    semAviso();
  });
});

describe("a tela da conversa excluída", () => {
  const conversa = <TelaConversa id={ID_DEMO} />;
  const resposta = () => screen.queryByRole("article", { name: "Resposta do assistente" });

  it("diz que foi excluída, sem reler; desfazer devolve a conversa com o rascunho", async () => {
    const { queryClient } = renderizar(tela({ conversa }));
    await screen.findByRole("article", { name: "Resposta do assistente" });
    await usuario.type(screen.getByRole("textbox", { name: "Pergunta" }), "Um rascunho");
    let leituras = 0;
    servidor.use(
      http.get("*/v1/conversas/:id", () => {
        leituras += 1;
        return undefined;
      }),
    );
    await excluir();
    expect(screen.getByRole("heading", { level: 1, name: "Conversa excluída" })).toBeInTheDocument();
    expect(resposta()).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Nova conversa", hidden: false })).toBeInTheDocument();
    // O fim de uma resposta pede a releitura: a API diria que ela não existe.
    await act(() => queryClient.invalidateQueries({ queryKey: chaves.conversa(ID_DEMO) }));
    expect(leituras).toBe(0);

    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await screen.findByRole("heading", { level: 1, name: NOME })).toBeInTheDocument();
    expect(resposta()).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Pergunta" })).toHaveValue("Um rascunho");
    await act(() => delay(50));
    expect(resposta()).toBeInTheDocument();
  });

  describe("com uma resposta a caminho", () => {
    let conversador: Conversador;
    function Sonda() {
      conversador = useConversador();
      return conversa;
    }
    const respostas = () => screen.queryAllByRole("article", { name: "Resposta do assistente" });

    /** Pergunta e exclui a conversa enquanto a API responde. O ponteiro segura o aviso na tela. */
    async function perguntarEExcluir() {
      servidor.use(...handlers("sempre", { intervaloDoChatMs: 60 }));
      renderizar(tela({ conversa: <Sonda /> }));
      await screen.findByRole("article", { name: "Resposta do assistente" });
      await usuario.type(screen.getByRole("textbox", { name: "Pergunta" }), "E os imóveis?{Enter}");
      await waitFor(() => expect(conversador.daConversa(ID_DEMO)?.fase).toBe("verificando"));
      const ouvidos = ouvirAnuncios();
      await excluir();
      await waitFor(() => expect(ouvidos).toHaveLength(1));
      await usuario.hover(aviso());
      return ouvidos;
    }

    it("nada é dito enquanto ela está excluída; desfazer a devolve com a resposta que chegou", async () => {
      const ouvidos = await perguntarEExcluir();
      expect(conversador.daConversa(ID_DEMO)).not.toBeNull();
      await passar(3_000);
      expect(conversador.daConversa(ID_DEMO)).toBeNull();
      expect(respostas()).toHaveLength(0);
      expect(ouvidos).toHaveLength(1);

      await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
      await waitFor(() => expect(respostas()).toHaveLength(2));
      await passar(200);
      expect(ouvidos.slice(1)).toEqual([de(NOME, RESTAURADA)]);
    });

    it("com o menu fechado, a pergunta é interrompida quando o prazo da API passa", async () => {
      controlarLargura()(false);
      const soltar = segurar("post", "*/v1/chat");
      onTestFinished(soltar);
      renderizar(tela({ conversa: <Sonda /> }));
      await screen.findByRole("article", { name: "Resposta do assistente" });
      await usuario.type(screen.getByRole("textbox", { name: "Pergunta" }), "E os imóveis?{Enter}");
      await abrirMenu();
      await excluir();
      await usuario.click(screen.getByRole("button", { name: "Fechar menu" }));
      semAviso();
      await passar(29_000);
      expect(conversador.daConversa(ID_DEMO)).not.toBeNull();
      await passar(1_500);
      expect(conversador.daConversa(ID_DEMO)).toBeNull();
    });

    it("a pergunta só é interrompida quando não dá mais para desfazer", async () => {
      await perguntarEExcluir();
      expect(conversador.daConversa(ID_DEMO)).not.toBeNull();
      act(() => aviso().focus());
      await usuario.keyboard("{Escape}");
      expect(conversador.daConversa(ID_DEMO)).toBeNull();
    });
  });

  it("a página que estava a caminho não a traz de volta", async () => {
    const { rerender } = renderizar(tela());
    await excluir();
    rerender(tela({ conversa: <TelaConversa id={ID_DEMO} inicial={conversaDeExemplo(ID_DEMO, AGORA)} /> }));
    expect(screen.getByRole("heading", { level: 1, name: "Conversa excluída" })).toBeInTheDocument();
    expect(resposta()).not.toBeInTheDocument();
  });
});
