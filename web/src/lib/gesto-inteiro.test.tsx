import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useSoGestoInteiro } from "./gesto-inteiro";

const aoClicar = vi.fn();
const botao = (nome: string) => screen.getByRole("button", { name: nome });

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

/** O clique como o navegador o entrega: com a contagem e, nos mais novos, com o que o fez. */
function clicar(alvo: Element, pointerType?: string, detail = 1) {
  const clique = new MouseEvent("click", { bubbles: true, cancelable: true, detail });
  fireEvent(alvo, pointerType === undefined ? clique : Object.assign(clique, { pointerType }));
}

describe("só vale o gesto que começa e termina no mesmo botão", () => {
  beforeEach(() => {
    aoClicar.mockClear();
    render(<Dialogo />);
    botao("Voltar").focus();
  });

  it.each(["[MouseLeft]", "[TouchA]"])("inteiro, ele vale: %s", async (keys) => {
    await userEvent.pointer({ keys, target: screen.getByText("Excluir") });
    expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
    expect(botao("Excluir")).toHaveFocus();
  });

  it("o botão é um só, do texto à borda", () => {
    fireEvent.pointerDown(screen.getByText("Excluir"));
    clicar(botao("Excluir"), "touch");
    expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
  });

  it.each(["touch", "mouse", "pen", undefined])(
    "o que já tinha começado não vale, nem muda o foco: %s",
    (tipo) => {
      const alvo = botao("Excluir");
      fireEvent.pointerUp(alvo);
      // O navegador só muda o foco se ninguém recusar o `mousedown`.
      expect(fireEvent.mouseDown(alvo, { detail: 1 })).toBe(false);
      clicar(alvo, tipo);
      expect(aoClicar).not.toHaveBeenCalled();
    },
  );

  it.each([
    ["no texto", () => screen.getByText("Excluir a conversa?")],
    ["em outro botão", () => botao("Voltar")],
  ])("nem o que começou %s", (_, daqui) => {
    fireEvent.pointerDown(daqui());
    clicar(botao("Excluir"), "touch");
    expect(aoClicar).not.toHaveBeenCalled();
  });

  it("cada começo vale uma vez, e o interrompido, nenhuma", () => {
    const alvo = botao("Excluir");
    fireEvent.pointerDown(alvo);
    clicar(alvo, "touch");
    clicar(alvo, "touch");
    expect(aoClicar).toHaveBeenCalledOnce();
    fireEvent.pointerDown(alvo);
    fireEvent.pointerCancel(alvo);
    clicar(alvo, "touch");
    expect(aoClicar).toHaveBeenCalledOnce();
  });

  it.each([
    ["o teclado", "", 0],
    ["o teclado, em navegador que não diz o que fez o clique", undefined, 0],
    ["a tecnologia assistiva", "", 1],
  ])("%s não tem gesto, e vale sempre", (_, pointerType, detail) => {
    clicar(botao("Excluir"), pointerType, detail);
    expect(aoClicar.mock.calls).toEqual([["Excluir"]]);
  });
});
