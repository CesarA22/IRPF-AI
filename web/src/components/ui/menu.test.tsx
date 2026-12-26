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
      ["d", "Do meio"],
      ["{Control>}{End}{/Control}{ArrowDown}", "Primeira"],
      ["{Shift>}{Home}{/Shift}{ArrowUp}", "Última"],
    ])("aberto pelo mouse, %s e Enter: %s", async (tecla, rotulo) => {
      await usuario.click(botao());
      await usuario.keyboard(`${tecla}{Enter}`);
      await waitFor(() => expect(escolhidas).toEqual([rotulo]));
    });
  });

  describe("a letra leva ao item que começa com ela", () => {
    const usuario = userEvent.setup({ delay: null });
    const passar = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    const item = (nome: string) => screen.getByRole("menuitem", { name: nome });
    const escolher = vi.fn();
    beforeEach(async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      escolher.mockClear();
      const acoes = ["Renomear", "Arquivar", "Desarquivar", "Destacar", "Excluir"].map((rotulo) => ({
        rotulo,
        icone: null,
        aoEscolher: () => escolher(rotulo),
      }));
      render(<Menu gatilho={<button type="button">Opções</button>} acoes={acoes} />);
      act(() => botao().focus());
      await usuario.keyboard("{Enter}");
      await passar(0);
      expect(item("Renomear")).toHaveFocus();
    });

    it.each([
      ["e{Home}", "Renomear"],
      ["e{PageUp}", "Renomear"],
      ["{End}r{End}", "Excluir"],
      ["{End}r{PageDown}", "Excluir"],
      ["e{ArrowUp}", "Destacar"],
      ["{End}r{ArrowDown}", "Arquivar"],
      ["{Shift>}E{/Shift}{Home}", "Renomear"],
      ["{Home}e", "Excluir"],
    ])("a tecla mais recente vence, mesmo depois de o tempo passar: %s, %s", async (teclas, nome) => {
      await usuario.keyboard(teclas);
      expect(item(nome)).toHaveFocus();
      await passar(5_000);
      expect(item(nome)).toHaveFocus();
      await usuario.keyboard("{Enter}");
      await passar(0);
      expect(escolher.mock.calls).toEqual([[nome]]);
    });

    it.each([
      ["várias letras são um começo só", "dest", "Destacar"],
      ["o item em que se está continua valendo", "des", "Desarquivar"],
      ["a mesma letra passa ao seguinte", "dd", "Destacar"],
      ["e depois do último, volta ao primeiro", "ddd", "Desarquivar"],
      ["a procura dá a volta no menu", "{End}a", "Arquivar"],
      ["em maiúscula", "{Shift>}D{/Shift}", "Desarquivar"],
      ["nenhum começa assim", "ex{Home}z", "Renomear"],
      ["com Ctrl, não é busca", "{Control>}e{/Control}", "Renomear"],
      ["com Alt, não é busca", "{Alt>}e{/Alt}", "Renomear"],
      ["com Meta, não é busca", "{Meta>}e{/Meta}", "Renomear"],
    ])("%s: %s, %s", async (_, teclas, nome) => {
      await usuario.keyboard(teclas);
      expect(item(nome)).toHaveFocus();
    });

    it("o atalho do app passa pelo menu aberto", async () => {
      const ouvidas: string[] = [];
      const ouvir = ({ key }: KeyboardEvent) => void ouvidas.push(key);
      window.addEventListener("keydown", ouvir);
      await usuario.keyboard("{Control>}k{/Control}");
      window.removeEventListener("keydown", ouvir);
      expect(ouvidas).toEqual(["Control", "k"]);
    });

    it("um segundo sem letra, e a próxima começa outra busca", async () => {
      await usuario.keyboard("d");
      await passar(800);
      await usuario.keyboard("e");
      expect(item("Desarquivar")).toHaveFocus();
      await passar(1_000);
      await usuario.keyboard("e");
      expect(item("Excluir")).toHaveFocus();
    });

    it("no meio da busca, o espaço é uma letra; antes e depois dela, escolhe", async () => {
      await usuario.keyboard("d ");
      await passar(800);
      expect(item("Desarquivar")).toHaveFocus();
      expect(escolher).not.toHaveBeenCalled();
      await passar(1_000);
      await usuario.keyboard(" ");
      await passar(0);
      expect(escolher.mock.calls).toEqual([["Desarquivar"]]);
    });

    it("a seta encerra a busca: o espaço escolhe, e a letra seguinte começa outra", async () => {
      await usuario.keyboard("d{Home}e");
      expect(item("Excluir")).toHaveFocus();
      await usuario.keyboard("{Home} ");
      await passar(0);
      expect(escolher.mock.calls).toEqual([["Renomear"]]);
    });

    it("o menu reaberto começa outra busca", async () => {
      await usuario.keyboard("d{Escape}");
      await passar(0);
      await usuario.keyboard("{Enter}");
      await passar(0);
      await usuario.keyboard("e");
      expect(item("Excluir")).toHaveFocus();
    });
  });
});
