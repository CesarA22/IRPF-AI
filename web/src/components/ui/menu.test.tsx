import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Menu } from "./menu";

const botao = () => screen.getByRole("button", { name: "Opções" });

function montar(aoEscolher: () => void) {
  render(
    <>
      <Menu
        gatilho={<button type="button">Opções</button>}
        acoes={[{ rotulo: "Renomear", icone: null, aoEscolher }]}
      />
      <input aria-label="Nome" />
    </>,
  );
}

describe("Menu", () => {
  it("a ação começa com o menu fora da tela, e o foco fica onde ela o põe", async () => {
    const menuNaTela: boolean[] = [];
    montar(() => {
      menuNaTela.push(screen.queryByRole("menu") !== null);
      screen.getByRole("textbox").focus();
    });
    await userEvent.click(botao());
    await userEvent.click(await screen.findByRole("menuitem", { name: "Renomear" }));
    await waitFor(() => expect(menuNaTela).toEqual([false]));
    expect(screen.getByRole("textbox")).toHaveFocus();
  });

  it("fechado com Esc, o foco volta ao botão, e a ação de antes não se repete", async () => {
    const aoEscolher = vi.fn();
    montar(aoEscolher);
    await userEvent.click(botao());
    await userEvent.click(await screen.findByRole("menuitem", { name: "Renomear" }));
    await waitFor(() => expect(aoEscolher).toHaveBeenCalledOnce());

    await userEvent.click(botao());
    await screen.findByRole("menu");
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(botao()).toHaveFocus());
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(aoEscolher).toHaveBeenCalledOnce();
  });

  describe("cada tecla vale para a seguinte, sem tempo nenhum entre elas", () => {
    const usuario = userEvent.setup({ delay: null });
    let escolhidas: string[];
    beforeEach(() => {
      escolhidas = [];
      const acoes = ["Primeira", "Do meio", "Última"].map((rotulo) => ({
        rotulo,
        icone: null,
        aoEscolher: () => void escolhidas.push(rotulo),
      }));
      render(<Menu gatilho={<button type="button">Opções</button>} acoes={acoes} />);
    });

    it.each([
      ["{End}", "Última"],
      ["{End}{Home}", "Primeira"],
      ["{PageDown}", "Última"],
      ["{PageDown}{PageUp}", "Primeira"],
      ["{ArrowDown}", "Do meio"],
      ["{ArrowDown}{ArrowDown}{ArrowDown}", "Última"],
      ["{End}{ArrowUp}", "Do meio"],
      ["{ArrowUp}", "Primeira"],
      ["{Shift>}{End}{/Shift}", "Primeira"],
      ["{Control>}{End}{/Control}", "Primeira"],
      ["{Alt>}{End}{/Alt}", "Primeira"],
      ["{Meta>}{End}{/Meta}", "Primeira"],
    ])("aberto por Enter, %s e Enter: %s", async (teclas, rotulo) => {
      act(() => botao().focus());
      await usuario.keyboard(`{Enter}${teclas}{Enter}`);
      await waitFor(() => expect(escolhidas).toEqual([rotulo]));
    });

    it.each([
      ["{ArrowDown}", "Primeira"],
      ["{ArrowUp}", "Última"],
      ["{End}", "Última"],
      ["{Home}", "Primeira"],
    ])("aberto pelo mouse, %s e Enter: %s", async (tecla, rotulo) => {
      await usuario.click(botao());
      await usuario.keyboard(`${tecla}{Enter}`);
      await waitFor(() => expect(escolhidas).toEqual([rotulo]));
    });
  });
});
