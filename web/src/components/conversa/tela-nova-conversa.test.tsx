import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useEffect, type ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ID_DEMO } from "../../../mocks/dados.ts";
import { ContextoDoShell } from "@/components/shell/contexto";
import { lerSessao } from "@/lib/api/cliente";
import { useChegada, type Chegada } from "@/lib/chat/provedor";
import { pedidosDoChat, segurarOChat, turnosEnviados, type PedidoDoChat } from "@/test/chat";
import { NA_TELA, ouvirAnuncios, renderizar } from "@/test/render";
import { handlers, servidor } from "@/test/servidor";
import { controlesDoShell } from "@/test/shell";
import { TelaNovaConversa } from "./tela-nova-conversa";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

beforeEach(async () => {
  router.replace.mockReset();
  depoisDoMenu.mockReset().mockImplementation((acao) => acao());
  // Como no app: a sessão é lida ao abrir, e o token de CSRF já está à mão no primeiro envio.
  await lerSessao();
});

/** Sem gaveta, o foco se move na hora. O teste que tem uma aberta guarda a ação e a solta depois. */
const depoisDoMenu = vi.fn<(acao: () => void) => void>();
const noContextoDoShell = (elemento: ReactElement) => (
  <ContextoDoShell value={controlesDoShell({ depoisDoMenu })}>{elemento}</ContextoDoShell>
);
const noShell = (elemento: ReactElement) => renderizar(noContextoDoShell(elemento));

const PERGUNTA = "Quais são os cinco dossiês mais complexos?";
const DA_CONVERSA = /^\/conversas\/[0-9a-f]{32}$/;
const campo = () => screen.getByLabelText("Pergunta");
const botao = () => screen.getByRole("button", { name: "Enviar pergunta" });
const botaoDeParar = () => screen.getByRole("button", { name: "Parar resposta" });
const COM_FOLGA = { timeout: 4000 };

/** A API recusa o próximo envio, uma vez só. */
const recusarUmaVez = (status: number, code: string, cabecalhos: Record<string, string> = {}) =>
  servidor.use(
    http.post(
      "*/v1/chat",
      () =>
        HttpResponse.json(
          { error: { code, message: "Recusado.", request_id: "req-teste" } },
          { status, headers: cabecalhos },
        ),
      { once: true },
    ),
  );

// Sem pausa entre as teclas: em máquina carregada, a pausa padrão estoura o prazo do teste.
const teclado = userEvent.setup({ delay: null });

describe("TelaNovaConversa", () => {
  // O primeiro do arquivo também desenha a primeira tela, o que demora: com a máquina cheia, chegou a 3,8 s.
  it("Enter envia a primeira pergunta e leva à conversa criada, uma vez só", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
    const soltar = segurarOChat();
    noShell(<TelaNovaConversa hora={9} />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);

    // Enquanto a API não devolve a conversa, a pergunta fica no campo e o andamento aparece.
    expect(campo()).toHaveValue(PERGUNTA);
    expect(screen.getByRole("button", { name: "Parar resposta" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enviar pergunta" })).not.toBeInTheDocument();
    const andamento = screen.getByRole("status", { name: "Andamento da resposta" });
    expect(andamento).toHaveTextContent("Enviando a pergunta");
    // A linha que se vê é outra, e o leitor de tela não a lê: a etapa sairia duas vezes.
    const linha = screen.getByText("Enviando a pergunta", { ignore: "[role=status]" });
    expect(linha).toHaveAttribute("aria-hidden", "true");
    expect(router.replace).not.toHaveBeenCalled();

    soltar();
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(router.replace).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(DA_CONVERSA));
    // O turno segue até o fim, e a tela não navega de novo nem volta a aceitar o envio.
    await waitFor(() => expect(botao()).toBeDisabled(), COM_FOLGA);
    await new Promise((resolver) => setTimeout(resolver, 100));
    expect(router.replace).toHaveBeenCalledTimes(1);
    expect(botao()).toBeDisabled();
  }, 15_000);

  it("o botão envia do mesmo jeito", async () => {
    noShell(<TelaNovaConversa hora={9} />);
    await teclado.click(screen.getByRole("button", { name: PERGUNTA }));
    await teclado.click(botao());

    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(router.replace).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(DA_CONVERSA));
  });

  it("o título é a saudação, com o que a tela pede embaixo", async () => {
    noShell(<TelaNovaConversa hora={9} />);
    await waitFor(
      () =>
        expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
          /^(Bom dia|Boa tarde|Boa noite), Helena\. O que você quer verificar\?$/,
        ),
      COM_FOLGA,
    );
  });

  it("Enter durante o envio não manda a pergunta outra vez", async () => {
    const enviados = turnosEnviados();
    const soltar = segurarOChat();
    noShell(<TelaNovaConversa hora={9} />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}{Enter}`);

    soltar();
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(enviados).toHaveLength(1);
  });

  it("se a API recusa, a pergunta continua no campo com o motivo, e enviar de novo usa o mesmo turno", async () => {
    recusarUmaVez(503, "servico_indisponivel");
    const enviados = turnosEnviados();
    noShell(<TelaNovaConversa hora={9} />);
    const ouvidos = ouvirAnuncios();
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);

    expect(await screen.findByRole("alert", undefined, COM_FOLGA)).toHaveTextContent(
      "Não foi possível enviar a pergunta. Envie de novo.",
    );
    // O alerta já é lido por si: o mesmo texto na outra região seria lido duas vezes.
    expect(ouvidos).toEqual([]);
    expect(campo()).toHaveValue(PERGUNTA);
    expect(botao()).toBeEnabled();
    expect(router.replace).not.toHaveBeenCalled();

    await teclado.click(botao());
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(enviados).toHaveLength(2);
    expect(enviados[1]).toBe(enviados[0]);
  });

  it("pergunta reescrita depois da falha vai como um turno novo", async () => {
    recusarUmaVez(503, "servico_indisponivel");
    const enviados = turnosEnviados();
    noShell(<TelaNovaConversa hora={9} />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);
    await screen.findByRole("alert", undefined, COM_FOLGA);

    await teclado.type(campo(), " E os mais simples?{Enter}");
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(enviados).toHaveLength(2);
    expect(enviados[1]).not.toBe(enviados[0]);
  });

  it("limite de pedidos: diz quanto esperar", async () => {
    recusarUmaVez(429, "limite_excedido", { "Retry-After": "30" });
    noShell(<TelaNovaConversa hora={9} />);
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);

    expect(await screen.findByRole("alert", undefined, COM_FOLGA)).toHaveTextContent(
      "Muitas perguntas em pouco tempo. Envie de novo em 30 s.",
    );
  });

  it("parar o primeiro envio: a pergunta continua no campo, sem alarme, e enviar de novo usa o mesmo turno", async () => {
    const enviados = turnosEnviados();
    const soltar = segurarOChat();
    noShell(<TelaNovaConversa hora={9} />);
    const ouvidos = ouvirAnuncios();
    await teclado.type(campo(), `${PERGUNTA}{Enter}`);
    await teclado.click(screen.getByRole("button", { name: "Parar resposta" }));

    const INTERROMPIDO = "O envio foi interrompido. A pergunta continua aqui.";
    const aviso = await screen.findByText(INTERROMPIDO, NA_TELA, COM_FOLGA);
    expect(ouvidos).toEqual([INTERROMPIDO]);
    expect(aviso).not.toHaveClass("text-danger");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(campo()).toHaveValue(PERGUNTA);
    expect(router.replace).not.toHaveBeenCalled();

    soltar();
    await teclado.click(botao());
    await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
    expect(new Set(enviados).size).toBe(1);
  });

  describe("a ida para a conversa criada", () => {
    /** O aviso que a tela inicial deixa para a da conversa. */
    const visto: { chegada: Chegada | null } = { chegada: null };
    function Sonda() {
      const chegada = useChegada();
      useEffect(() => {
        visto.chegada = chegada;
      }, [chegada]);
      return null;
    }
    const comSonda = () =>
      noShell(
        <>
          <TelaNovaConversa hora={9} />
          <Sonda />
        </>,
      );
    const destino = (ida: number) =>
      /([0-9a-f]{32})$/.exec(String(router.replace.mock.calls[ida]?.[0]))?.[1] ?? "";
    /** No menu ou pelo atalho. A navegação começa em seguida, e esta tela fica até ela terminar. */
    const escolher = (lugar: string) => act(async () => visto.chegada!.escolher(lugar));
    const OUTRA = `/conversas/${ID_DEMO}`;
    /** Uma pergunta por conversa: diz quantas chegaram à API e se cada uma pediu a sua. */
    const conversasCriadas = (pedidos: PedidoDoChat[]) =>
      new Set(pedidos.filter((p) => p.nova).map((p) => p.conversa)).size;

    it("avisa que a chegada vem de um envio (o foco volta ao campo lá)", async () => {
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);

      expect(destino(0)).toHaveLength(32);
      expect(visto.chegada?.turnoDoEnvio(destino(0))).toMatch(/^[0-9a-f]{32}$/);
      expect(visto.chegada?.turnoDoEnvio("f".repeat(32))).toBeNull();
    });

    it("depois que a tela sai, a resposta da API não leva a pessoa a lugar nenhum", async () => {
      servidor.use(...handlers("sempre", { intervaloDoChatMs: 15 }));
      const soltar = segurarOChat();
      const { rerender } = comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      // Pelo botão Voltar do navegador, que não passa pelo menu.
      rerender(noContextoDoShell(<Sonda />));
      const respondida = new Promise((resolver) => servidor.events.on("response:mocked", resolver));
      soltar();
      await respondida;
      await new Promise((resolver) => setTimeout(resolver, 100));
      expect(router.replace).not.toHaveBeenCalled();
    });

    it("quem escolhe outra conversa antes de a API responder não é levado para a nova", async () => {
      const soltar = segurarOChat();
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      await escolher(OUTRA);
      soltar();

      // A resposta chega inteira. A tela, que só espera a outra abrir, não deixa enviar de novo.
      const andamento = screen.getByRole("status", { name: "Andamento da resposta" });
      await waitFor(() => expect(andamento).toBeEmptyDOMElement(), COM_FOLGA);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(botao()).toBeDisabled();
      expect(router.replace).not.toHaveBeenCalled();
    });

    it("quem pede 'Nova conversa' antes de a API responder recomeça em branco quando ela responde", async () => {
      const pedidos = pedidosDoChat();
      servidor.use(...handlers("sempre", { intervaloDoChatMs: 30 }));
      const soltar = segurarOChat();
      comSonda();
      // A pergunta sai sem os espaços das pontas, e o campo ainda os tem.
      await teclado.type(campo(), `${PERGUNTA} {Enter}`);
      // O último pedido é o que vale, mesmo que ela tenha passado por outra conversa antes.
      await escolher(OUTRA);
      await escolher("/");
      // Até lá o envio pode falhar, e a pergunta não pode sumir.
      expect(campo()).toHaveValue(`${PERGUNTA} `);

      soltar();
      await waitFor(() => expect(campo()).toHaveValue(""), COM_FOLGA);
      expect(campo()).toHaveFocus();
      expect(router.replace).not.toHaveBeenCalled();
      // A primeira ainda está sendo respondida, na conversa dela: aqui não aparece nada disso.
      expect(screen.getByRole("status", { name: "Andamento da resposta" })).toBeEmptyDOMElement();

      await teclado.type(campo(), "E quais estão sem documento?{Enter}");
      await waitFor(() => expect(router.replace).toHaveBeenCalledTimes(1), COM_FOLGA);
      expect(conversasCriadas(pedidos)).toBe(2);
      expect(destino(0)).toBe(pedidos.at(-1)?.conversa);
    });

    it("o que a pessoa escreve depois de pedir 'Nova conversa' toma o lugar da pergunta e não se perde", async () => {
      const soltar = segurarOChat();
      comSonda();
      await teclado.type(campo(), `${PERGUNTA} {Enter}`);
      screen.getByRole("button", { name: /mais complexos/ }).focus();
      await escolher("/");
      expect(campo()).toHaveFocus();
      await teclado.keyboard("E quais estão sem documento?");
      expect(campo()).toHaveValue("E quais estão sem documento?");

      soltar();
      await waitFor(() => expect(botao()).toBeEnabled(), COM_FOLGA);
      expect(campo()).toHaveValue("E quais estão sem documento?");
      expect(router.replace).not.toHaveBeenCalled();
    });

    it("o rascunho escrito durante a espera não é apagado nem selecionado", async () => {
      const soltar = segurarOChat();
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      await teclado.clear(campo());
      await teclado.type(campo(), "E quais estão");
      await escolher("/");
      await teclado.keyboard(" sem documento?");
      expect(campo()).toHaveValue("E quais estão sem documento?");
      soltar();
      await waitFor(() => expect(botao()).toBeEnabled(), COM_FOLGA);
      expect(campo()).toHaveValue("E quais estão sem documento?");
    });

    it("depois de recomeçar, a mesma pergunta escrita de novo é um rascunho, e só continua", async () => {
      const soltar = segurarOChat();
      comSonda();
      const exemplo = screen.getByRole("button", { name: PERGUNTA });
      await teclado.click(exemplo);
      await teclado.click(botao());
      await escolher("/");
      soltar();
      await waitFor(() => expect(campo()).toHaveValue(""), COM_FOLGA);

      await teclado.click(exemplo);
      await escolher("/");
      await teclado.keyboard(" Aqui.");
      expect(campo()).toHaveValue(`${PERGUNTA} Aqui.`);
    });

    describe.each([
      ["que falhou", (falhar: () => void) => falhar()],
      ["que a pessoa parou", () => botaoDeParar().click()],
    ])("a pergunta %s é um rascunho, e só continua", (_, parar) => {
      it.each([
        ["depois disso", [false, true]],
        ["antes disso", [true, false]],
        ["antes e depois disso", [true, true]],
      ])("'Nova conversa' %s", async (_, [antes, depois]) => {
        recusarUmaVez(503, "servico_indisponivel");
        const falhar = segurarOChat();
        comSonda();
        await teclado.type(campo(), `${PERGUNTA}{Enter}`);
        if (antes) await escolher("/");
        act(() => parar(falhar));
        await screen.findByText(/^(Não foi possível enviar|O envio foi interrompido)/, NA_TELA, COM_FOLGA);
        if (depois) await escolher("/");
        await teclado.keyboard(" Aqui.");
        expect(campo()).toHaveValue(`${PERGUNTA} Aqui.`);
      });
    });

    it("a seleção que a pessoa fez em outro texto fica quando o envio falha", async () => {
      recusarUmaVez(503, "servico_indisponivel");
      const falhar = segurarOChat();
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      await teclado.clear(campo());
      await teclado.type(campo(), "Outro rascunho");
      act(() => (campo() as HTMLTextAreaElement).select());
      act(() => falhar());
      await screen.findByText(/^Não foi possível enviar/, NA_TELA, COM_FOLGA);
      await teclado.keyboard("Este");
      expect(campo()).toHaveValue("Este");
    });

    it("a seleção de um trecho da pergunta também fica", async () => {
      recusarUmaVez(503, "servico_indisponivel");
      const falhar = segurarOChat();
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      act(() => (campo() as HTMLTextAreaElement).setSelectionRange(0, 5));
      act(() => falhar());
      await screen.findByText(/^Não foi possível enviar/, NA_TELA, COM_FOLGA);
      await teclado.keyboard("Este");
      expect(campo()).toHaveValue(`Este${PERGUNTA.slice(5)}`);
    });

    it("'Nova conversa' sem nada enviado também leva o foco ao campo, e o texto fica", async () => {
      comSonda();
      await teclado.type(campo(), "Quais");
      act(() => botao().focus());
      await escolher("/");
      await teclado.keyboard(" dossiês?");
      expect(campo()).toHaveValue("Quais dossiês?");
    });

    it("com a gaveta aberta, o foco espera ela fechar, e quem mudou de ideia nesse meio tempo não o recebe", async () => {
      segurarOChat();
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      const daGaveta = botaoDeParar();
      act(() => daGaveta.focus());
      depoisDoMenu.mockImplementation(() => undefined);
      const fechar = () => act(() => depoisDoMenu.mock.lastCall![0]());

      await escolher("/");
      await escolher(OUTRA);
      fechar();
      expect(daGaveta).toHaveFocus();

      await escolher("/");
      expect(daGaveta).toHaveFocus();
      fechar();
      expect(campo()).toHaveFocus();
    });

    it("se o envio falha depois do pedido de 'Nova conversa', a pergunta continua no campo e ainda leva à conversa", async () => {
      recusarUmaVez(503, "servico_indisponivel");
      comSonda();
      await teclado.type(campo(), PERGUNTA);
      await teclado.click(botao());
      await escolher("/");
      await screen.findByRole("alert", undefined, COM_FOLGA);
      expect(campo()).toHaveValue(PERGUNTA);
      // Parada, ela é um rascunho: pedir de novo a tela em que ele está não o apaga.
      await escolher("/");
      expect(campo()).toHaveValue(PERGUNTA);

      await teclado.click(botao());
      await waitFor(() => expect(router.replace).toHaveBeenCalledTimes(1), COM_FOLGA);
    });

    it("quem escolhe outra conversa no meio dela espera na tela como ela estava", async () => {
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
      await escolher(OUTRA);
      expect(campo()).toHaveValue(PERGUNTA);
      await waitFor(() => expect(botao()).toBeDisabled(), COM_FOLGA);
    });

    it("quem pede 'Nova conversa' no meio dela recomeça em branco, e o aviso não vale mais", async () => {
      comSonda();
      await teclado.type(campo(), `${PERGUNTA}{Enter}`);
      await waitFor(() => expect(router.replace).toHaveBeenCalled(), COM_FOLGA);
      // Durante a ida, a pergunta continua no campo e não pode ser enviada de novo.
      expect(campo()).toHaveValue(PERGUNTA);
      await waitFor(() => expect(botao()).toBeDisabled(), COM_FOLGA);
      expect(visto.chegada?.turnoDoEnvio(destino(0))).not.toBeNull();

      screen.getByRole("button", { name: /mais complexos/ }).focus();
      await escolher("/");
      expect(campo()).toHaveValue("");
      expect(campo()).toHaveFocus();
      expect(visto.chegada?.turnoDoEnvio(destino(0))).toBeNull();

      await teclado.type(campo(), "E quais estão sem documento?{Enter}");
      await waitFor(() => expect(router.replace).toHaveBeenCalledTimes(2), COM_FOLGA);
      expect(destino(1)).not.toBe(destino(0));
      expect(visto.chegada?.turnoDoEnvio(destino(1))).not.toBeNull();
    });

    it("quem volta à tela inicial antes de a conversa abrir também gasta o aviso", () => {
      const { rerender } = noShell(<Sonda />);
      visto.chegada?.anotar(ID_DEMO, "0a".repeat(16));
      rerender(noContextoDoShell(<TelaNovaConversa hora={9} />));
      expect(visto.chegada?.turnoDoEnvio(ID_DEMO)).toBeNull();
    });
  });
});
