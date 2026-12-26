import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useSoGestoInteiro } from "./gesto-inteiro";

const aoClicar = vi.fn();
const botao = (nome: string) => screen.getByRole("button", { name: nome });
const doTexto = () => screen.getByText("Excluir a conversa?");

function Dialogo() {
  return (
    <div {...useSoGestoInteiro()}>
      <p>Excluir a conversa?</p>
      <button onClick={() => aoClicar("Voltar")}>Voltar</button>
      <button onClick={() => aoClicar("Excluir")}>
        <span>Excluir</span>
      </button>
    </div>
  );
}

const DEDO = { pointerId: 4, pointerType: "touch" };
const MOUSE = { pointerId: 1, pointerType: "mouse" };
const CANETA = { pointerId: 7, pointerType: "pen" };
type Ponteiro = typeof DEDO;

const clicar = (alvo: Element, de: Partial<Ponteiro>, detail = 1) =>
  fireEvent(alvo, Object.assign(new MouseEvent("click", { bubbles: true, cancelable: true, detail }), de));

describe("só vale o gesto que começa e termina no mesmo botão", () => {
  let refazer: () => void;
  beforeEach(() => {
    aoClicar.mockClear();
    const { rerender } = render(<Dialogo />);
    refazer = () => rerender(<Dialogo />);
    botao("Voltar").focus();
  });

  it.each(["[MouseLeft]", "[TouchA]"])("inteiro, ele vale: %s", async (keys) => {
    await userEvent.pointer({ keys, target: screen.getByText("Excluir") });
    expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
    expect(botao("Excluir")).toHaveFocus();
  });

  it("a tela que se refaz no meio dele não o perde", () => {
    fireEvent.pointerDown(botao("Excluir"), DEDO);
    refazer();
    fireEvent.pointerUp(botao("Excluir"), DEDO);
    refazer();
    clicar(botao("Excluir"), DEDO);
    expect(aoClicar).toHaveBeenCalledOnce();
  });

  describe.each([
    ["diz de quem é", (dono: Ponteiro) => dono],
    // Assim faz o WebKit com o do toque.
    ["diz ser do mouse", () => MOUSE],
    // Assim faziam todos antes de 2024.
    ["não diz de quem é", () => ({})],
    // Nenhum dos que medi faz isto. Se algum fizer, o toque ainda responde à pergunta.
    ["diz ser de quem não soltou", (dono: Ponteiro) => ({ ...dono, pointerId: 99 })],
  ])("o clique %s", (_, dizer) => {
    /** O fim do gesto: o ponteiro solta em cima do alvo, e o navegador entrega o clique dele. */
    function terminar(alvo: Element, dono: Ponteiro) {
      fireEvent.pointerUp(alvo, dono);
      clicar(alvo, dizer(dono));
    }

    it.each([DEDO, MOUSE, CANETA])("o botão é um só, do texto à borda: $pointerType", (ponteiro) => {
      fireEvent.pointerDown(screen.getByText("Excluir"), ponteiro);
      terminar(botao("Excluir"), ponteiro);
      expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
    });

    it.each([DEDO, MOUSE, CANETA])("o que já tinha começado não vale: $pointerType", (ponteiro) => {
      terminar(botao("Excluir"), ponteiro);
      expect(aoClicar).not.toHaveBeenCalled();
    });

    it.each([
      ["no texto", doTexto],
      ["em outro botão", () => botao("Voltar")],
    ])("nem o que começou %s", (_onde, daqui) => {
      fireEvent.pointerDown(daqui(), DEDO);
      terminar(botao("Excluir"), DEDO);
      expect(aoClicar).not.toHaveBeenCalled();
    });

    it.each([
      ["o mouse", MOUSE],
      ["a caneta", CANETA],
    ])("o dedo de antes não aproveita o começo de outro, que ainda vale: %s", (_quem, outro) => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, outro);
      terminar(alvo, DEDO);
      expect(aoClicar).not.toHaveBeenCalled();
      terminar(alvo, outro);
      expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
    });

    it("nem se o outro começa entre a saída do dedo e o clique dele", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerUp(alvo, DEDO);
      fireEvent.pointerDown(alvo, MOUSE);
      clicar(alvo, dizer(DEDO));
      expect(aoClicar).not.toHaveBeenCalled();
      terminar(alvo, MOUSE);
      expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
    });

    it("nem se o outro foi o botão direito do mouse, que também não vale sozinho", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, { ...MOUSE, button: 2 });
      terminar(alvo, DEDO);
      terminar(alvo, MOUSE);
      expect(aoClicar).not.toHaveBeenCalled();
    });

    it("cada começo vale uma vez, e o interrompido, nenhuma", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, DEDO);
      terminar(alvo, DEDO);
      terminar(alvo, DEDO);
      expect(aoClicar).toHaveBeenCalledOnce();
      fireEvent.pointerDown(alvo, DEDO);
      fireEvent.pointerDown(alvo, MOUSE);
      fireEvent.pointerCancel(alvo, DEDO);
      terminar(alvo, DEDO);
      expect(aoClicar).toHaveBeenCalledOnce();
      terminar(alvo, MOUSE);
      expect(aoClicar).toHaveBeenCalledTimes(2);
    });

    it("o que escorregou para fora, e não deu clique, não conta no seguinte", () => {
      fireEvent.pointerDown(botao("Excluir"), DEDO);
      fireEvent.pointerUp(document.body, DEDO);
      fireEvent.pointerDown(botao("Voltar"), DEDO);
      terminar(botao("Voltar"), DEDO);
      expect(aoClicar.mock.calls).toEqual([["Voltar"]]);
    });
  });

  // O clique do dedo demora um instante, e outro ponteiro pode soltar nele.
  describe("quando outro solta entre a saída do dedo e o clique dele, vale o que o clique diz", () => {
    it.each([MOUSE, CANETA])("o dedo de antes não aproveita o começo de quem saiu: $pointerType", (outro) => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, outro);
      fireEvent.pointerUp(alvo, DEDO);
      fireEvent.pointerUp(doTexto(), outro);
      clicar(alvo, DEDO);
      expect(aoClicar).not.toHaveBeenCalled();
    });

    it("e o gesto inteiro do dedo continua a ser dele, uma vez só", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, DEDO);
      fireEvent.pointerUp(alvo, DEDO);
      fireEvent.pointerUp(alvo, CANETA);
      clicar(alvo, DEDO);
      expect(aoClicar).toHaveBeenCalledOnce();
      clicar(alvo, CANETA);
      clicar(alvo, DEDO);
      expect(aoClicar).toHaveBeenCalledOnce();
    });

    it("menos o do mouse, que no WebKit pode ser do toque: é sempre do último que soltou", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, { ...MOUSE, button: 2 });
      fireEvent.pointerUp(alvo, MOUSE);
      fireEvent.pointerDown(alvo, DEDO);
      fireEvent.pointerUp(alvo, DEDO);
      clicar(alvo, MOUSE);
      expect(aoClicar).toHaveBeenCalledOnce();
    });

    it("quem solta de novo volta a ser o último", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, { ...MOUSE, button: 2 });
      fireEvent.pointerUp(alvo, MOUSE);
      fireEvent.pointerUp(alvo, DEDO);
      fireEvent.pointerDown(alvo, MOUSE);
      fireEvent.pointerUp(alvo, MOUSE);
      clicar(alvo, MOUSE);
      expect(aoClicar).toHaveBeenCalledOnce();
    });
  });

  it.each([DEDO, MOUSE, CANETA])(
    "sem ninguém soltar, o clique que diz ser de um não vale: $pointerType",
    (um) => {
      const alvo = botao("Excluir");
      clicar(alvo, um);
      fireEvent.pointerDown(alvo, um);
      clicar(alvo, um);
      expect(aoClicar).not.toHaveBeenCalled();
      fireEvent.pointerUp(alvo, um);
      clicar(alvo, um);
      clicar(alvo, um);
      expect(aoClicar).toHaveBeenCalledOnce();
    },
  );

  // O navegador só muda o foco se ninguém recusar o `mousedown`, que não diz de quem é.
  describe("o foco só vai para o botão em que o gesto começou", () => {
    const mudaOFoco = (alvo: Element, button = 0) => fireEvent.mouseDown(alvo, { detail: 1, button });

    it("o do mouse, ao apertar, e o do toque, depois de o dedo sair", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerDown(alvo, MOUSE);
      expect(mudaOFoco(alvo)).toBe(true);
      fireEvent.pointerDown(alvo, DEDO);
      fireEvent.pointerUp(alvo, DEDO);
      expect(mudaOFoco(alvo)).toBe(true);
    });

    it("com o dedo de antes, ele fica onde estava", () => {
      const alvo = botao("Excluir");
      fireEvent.pointerUp(alvo, DEDO);
      expect(mudaOFoco(alvo)).toBe(false);
      fireEvent.pointerDown(alvo, MOUSE);
      expect(mudaOFoco(alvo)).toBe(true);
      fireEvent.pointerUp(alvo, DEDO);
      expect(mudaOFoco(alvo)).toBe(false);
    });

    it("com o botão direito também, e fora dos botões o mouse faz o que sempre fez", () => {
      fireEvent.pointerDown(botao("Excluir"), { ...MOUSE, button: 2 });
      expect(mudaOFoco(botao("Excluir"), 2)).toBe(false);
      fireEvent.pointerDown(doTexto(), { ...MOUSE, button: 1 });
      expect(mudaOFoco(doTexto(), 1)).toBe(true);
    });

    it("a tecnologia assistiva o leva", () => {
      expect(mudaOFoco(botao("Excluir"))).toBe(true);
    });
  });

  describe.each([
    ["o teclado", { pointerId: -1, pointerType: "" }, 0],
    ["o teclado, em navegador que não diz o que fez o clique", {}, 0],
    ["a tecnologia assistiva", { pointerId: -1, pointerType: "" }, 1],
  ])("%s não tem gesto, e vale sempre", (_, de, detail) => {
    it.each([
      ["sem ponteiro nenhum", () => {}],
      ["com o mouse apertado em outro botão", () => fireEvent.pointerDown(botao("Voltar"), MOUSE)],
      ["com o dedo de antes ainda na tela", () => fireEvent.pointerDown(document.body, DEDO)],
      ["entre a saída do dedo de antes e o clique dele", () => fireEvent.pointerUp(botao("Excluir"), DEDO)],
    ])("%s", (_quando, antes) => {
      antes();
      clicar(botao("Excluir"), de, detail);
      expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
    });

    it("e não gasta o gesto do dedo que soltou e ainda vai dar o clique", () => {
      fireEvent.pointerDown(botao("Voltar"), DEDO);
      fireEvent.pointerUp(botao("Voltar"), DEDO);
      clicar(botao("Excluir"), de, detail);
      clicar(botao("Voltar"), DEDO);
      expect(aoClicar.mock.calls).toEqual([["Excluir"], ["Voltar"]]);
    });
  });

  it("a tecnologia assistiva, em navegador que não diz o que fez o clique: vale se ninguém soltou aqui", () => {
    clicar(botao("Excluir"), {});
    expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
  });
});
