import { act, screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, conversasDeExemplo, ID_COMPARTILHADA, ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { TelaConversa } from "@/components/conversa/tela-conversa";
import { definirCsrf, irParaLogin } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import type { Conversador } from "@/lib/chat/conversador";
import { useConversador } from "@/lib/chat/provedor";
import {
  anotarPedidos,
  aviso,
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
import { NA_TELA, ouvirAnuncios, renderizar } from "@/test/render";
import { AGORA, handlers, servidor } from "@/test/servidor";

vi.mock("next/navigation", () => ({ useParams: () => ({}), useRouter: () => ({ push: vi.fn() }) }));
vi.mock(import("@/lib/api/cliente"), async (original) => ({ ...(await original()), irParaLogin: vi.fn() }));

const NOME = "Tipos de ativo por contribuinte";
const VIZINHA = "Cálculo do imposto devido";
const NAO_CONFIRMOU = "Não foi possível confirmar a exclusão. Tente de novo.";
const EXCLUIDA = "Conversa excluída. Dá para desfazer no fim da lista.";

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
const abrirMenu = () => usuario.click(screen.getByRole("button", { name: "Abrir menu" }));
/** Exclui pelo mouse e espera o diálogo sair. */
async function excluir(nome = NOME) {
  await pedirParaExcluir(nome);
  await usuario.click(excluirNoDialogo());
  await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
}

describe("excluir a conversa", () => {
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
    expect(aviso()).toHaveAccessibleName("Conversa excluída.");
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
    expect(ouvidos).toEqual(["Conversa restaurada."]);
  });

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

  it("pelo mouse: o foco fica na lista, e o leitor de tela ouve que dá para desfazer", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await excluir();
    await waitFor(() => expect(ouvidos).toEqual([EXCLUIDA]));
    expect(lista()).toHaveFocus();
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await linkDe(NOME)).toBeInTheDocument();
    await waitFor(() => expect(ouvidos).toEqual([EXCLUIDA, "Conversa restaurada."]));
  });

  it("a conversa compartilhada avisa que o link também cai", async () => {
    const compartilhada = conversasDeExemplo(AGORA).find((c) => c.id === ID_COMPARTILHADA)!;
    renderizar(tela());
    await pedirParaExcluir(compartilhada.titulo);
    expect(dialogo()).toHaveAccessibleDescription(/sai da lista, e o link público dela deixa de abrir\. Dá/);
  });

  it("o pseudônimo de um CPF no nome não aparece na pergunta", async () => {
    const itens = [{ ...conversasDeExemplo(AGORA)[0]!, titulo: `Dossiê <cpf:${"ab12".repeat(16)}>` }];
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
    renderizar(tela());
    await pedirParaExcluir("Dossiê [CPF]");
    expect(dialogo()).toHaveAccessibleDescription(/“Dossiê \[CPF\]” sai/);
    expect(document.body.innerHTML).not.toMatch(/cpf:|ab12/);
  });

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
    expect(aviso()).toHaveAccessibleName("Conversa excluída.");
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
      semAviso();
      await abrirMenu();
      await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
      expect(await linkDe(NOME)).toHaveFocus();
    });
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

  it("Esc fecha, e o foco volta para a lista", async () => {
    renderizar(tela());
    await excluir();
    act(() => aviso().focus());
    await usuario.keyboard("{Escape}");
    await waitFor(semAviso);
    expect(lista()).toHaveFocus();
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
    expect(aviso()).toHaveAccessibleName("Não dá mais para desfazer.");
    expect(ouvidos.at(-1)).toBe("Não dá mais para desfazer.");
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

  it("sem saber se ela voltou, oferece de novo; quando o aviso sai, a lista mostra o que a API tem", async () => {
    renderizar(tela());
    const ouvidos = ouvirAnuncios();
    await excluir();
    servidor.use(
      http.post("*/v1/conversas/:id/restaurar", () => erro(500)),
      http.get("*/v1/conversas/:id", () => erro(500)),
    );
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    const repetir = await screen.findByRole("button", { name: "Tentar de novo" });
    expect(aviso()).toHaveAccessibleName("Não foi possível confirmar que ela voltou.");
    expect(ouvidos.at(-1)).toBe("Não foi possível confirmar que ela voltou.");
    expect(repetir).toHaveFocus();
    expect(nomes()).not.toContain(NOME);

    // Ela tinha voltado: só a resposta se perdeu.
    const itens = conversasDeExemplo(AGORA).filter((c) => !c.arquivada);
    servidor.use(http.get("*/v1/conversas", () => HttpResponse.json({ itens, proximo_cursor: null })));
    await usuario.unhover(aviso());
    act(() => opcoesDe(VIZINHA).focus());
    await passar(6_000);
    semAviso();
    expect(await linkDe(NOME)).toBeInTheDocument();
  });

  it("outra exclusão toma o lugar do aviso; o desfazer que já tinha saído ainda vale", async () => {
    renderizar(tela());
    await excluir();
    const soltar = segurar("post", "*/v1/conversas/:id/restaurar");
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(screen.getByRole("button", { name: "Desfazendo…" })).toHaveAttribute("aria-busy", "true");
    await usuario.keyboard("{Enter}{Escape}");
    expect(aviso()).toBeInTheDocument();
    await excluir(VIZINHA);
    expect(screen.getByRole("button", { name: "Desfazer" })).toBeInTheDocument();
    soltar();
    expect(await linkDe(NOME)).toBeInTheDocument();
    expect(nomes()).not.toContain(VIZINHA);
    // O aviso é o da segunda, e continua valendo.
    await usuario.click(screen.getByRole("button", { name: "Desfazer" }));
    expect(await linkDe(VIZINHA)).toBeInTheDocument();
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
      expect(ouvidos.slice(1)).toEqual(["Conversa restaurada."]);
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
