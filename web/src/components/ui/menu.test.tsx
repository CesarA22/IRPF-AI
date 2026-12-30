import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { Menu } from "./menu";

const botao = () => screen.getByRole("button", { name: "Opções" });

function montar(aoEscolher: (escolha: { peloTeclado: boolean }) => void) {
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

  it("a ação sabe se veio do teclado ou do ponteiro", async () => {
    const aoEscolher = vi.fn();
    montar(aoEscolher);
    const usuario = userEvent.setup();
    const item = () => screen.findByRole("menuitem", { name: "Renomear" });
    const foi = (peloTeclado: boolean) =>
      waitFor(() => {
        expect(aoEscolher).toHaveBeenLastCalledWith({ peloTeclado });
        aoEscolher.mockClear();
      });

    await usuario.click(botao());
    await usuario.click(await item());
    await foi(false);
    for (const tecla of ["{Enter}", " "]) {
      botao().focus();
      await usuario.keyboard("{Enter}");
      expect(await item()).toHaveFocus();
      await usuario.keyboard(tecla);
      await foi(true);
    }
    // Aperta no botão, arrasta e solta no item.
    await usuario.pointer({ keys: "[MouseLeft>]", target: botao() });
    await usuario.pointer([{ target: await item() }, { keys: "[/MouseLeft]" }]);
    await foi(false);
    // O botão direito no item não escolhe nada, e o Enter que vem depois é do teclado.
    await usuario.click(botao());
    await usuario.pointer({ keys: "[MouseRight]", target: await item() });
    expect(aoEscolher).not.toHaveBeenCalled();
    await usuario.keyboard("{Enter}");
    await foi(true);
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

  describe("o segundo clique de um duplo, com o menu já fechado", () => {
    /** O item, na tela, vai de (100, 200) a (252, 232). Debaixo dele há um botão. */
    const LUGAR = new DOMRect(100, 200, 152, 32);
    const NO_ITEM = { clientX: 120, clientY: 210 };
    const deBaixo = () => screen.getByRole("button", { name: "De baixo" });
    const DEDO = { pointerId: 4, pointerType: "touch" };
    const MOUSE = { pointerId: 1, pointerType: "mouse" };
    /** O clique do user-event não diz de que ponteiro é, como se fosse da tecnologia assistiva. */
    const clique = (de: object) =>
      fireEvent(
        deBaixo(),
        Object.assign(new MouseEvent("click", { bubbles: true, cancelable: true, detail: 1 }), de),
      );
    /** O gesto inteiro, como o navegador o entrega. */
    function clicarEmBaixo(coords = NO_ITEM, ponteiro = MOUSE) {
      if (fireEvent.pointerDown(deBaixo(), { ...coords, ...ponteiro })) deBaixo().focus();
      fireEvent.pointerUp(deBaixo(), { ...coords, ...ponteiro });
      clique(ponteiro);
    }

    async function escolherENoMesmoInstante() {
      // A hora só anda quando o teste manda.
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
        this: HTMLElement,
      ) {
        return this.role === "menuitem" ? LUGAR : new DOMRect();
      });
      const aoClicar = vi.fn();
      const aoApertarFora = vi.fn();
      montar(() => {});
      render(<button onClick={aoClicar}>De baixo</button>);
      document.addEventListener("pointerdown", aoApertarFora);
      onTestFinished(() => document.removeEventListener("pointerdown", aoApertarFora));
      const usuario = userEvent.setup({ delay: null });
      const clicar = (target: Element) => usuario.pointer({ keys: "[MouseLeft]", target, coords: NO_ITEM });
      await usuario.click(botao());
      return { aoClicar, aoApertarFora, clicar, usuario, item: await screen.findByRole("menuitem") };
    }
    const passar = (ms: number) => vi.setSystemTime(Date.now() + ms);
    afterEach(() => {
      // O lugar é guardado até o primeiro gesto fora do prazo.
      passar(1_000);
      fireEvent.pointerUp(document.body);
      fireEvent.pointerDown(document.body);
      vi.useRealTimers();
      vi.restoreAllMocks();
    });

    it("não chega ao que estava debaixo do item, nem tira o foco de onde a ação o pôs", async () => {
      const { aoClicar, aoApertarFora, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();
      screen.getByRole("textbox").focus();
      aoApertarFora.mockClear();
      clicarEmBaixo();
      expect(aoClicar).not.toHaveBeenCalled();
      expect(screen.getByRole("textbox")).toHaveFocus();
      // Um diálogo que a ação acabou de abrir fecharia com o clique fora dele.
      expect(aoApertarFora).not.toHaveBeenCalled();
    });

    it("meio segundo depois, o lugar já não é do item", async () => {
      const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      passar(499);
      clicarEmBaixo();
      expect(aoClicar).not.toHaveBeenCalled();
      passar(1);
      clicarEmBaixo();
      expect(aoClicar).toHaveBeenCalledOnce();
      expect(deBaixo()).toHaveFocus();
    });

    it.each([
      ["diz de quem é", DEDO],
      ["diz ser do mouse", MOUSE],
      ["não diz de quem é", {}],
    ])("a pressão que começou a tempo é do item até o clique dela, que %s", async (_, dito) => {
      const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      passar(499);
      fireEvent.pointerDown(deBaixo(), { ...NO_ITEM, ...DEDO });
      passar(5_000);
      // Quanto ela demore, o teclado e os outros ponteiros não esperam.
      fireEvent.click(deBaixo());
      expect(aoClicar).toHaveBeenCalledOnce();
      clicarEmBaixo();
      expect(aoClicar).toHaveBeenCalledTimes(2);
      fireEvent.pointerUp(deBaixo(), DEDO);
      clique(dito);
      expect(aoClicar).toHaveBeenCalledTimes(2);
      clicarEmBaixo(NO_ITEM, DEDO);
      expect(aoClicar).toHaveBeenCalledTimes(3);
    });

    it("a tecnologia assistiva não tem gesto: vale na hora, e depois do duplo barrado", async () => {
      const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      const assistiva = { pointerId: -1, pointerType: "" };
      clique(assistiva);
      expect(aoClicar).toHaveBeenCalledTimes(1);
      fireEvent.pointerDown(deBaixo(), { ...NO_ITEM, ...DEDO });
      clique(assistiva);
      expect(aoClicar).toHaveBeenCalledTimes(2);
      fireEvent.pointerUp(deBaixo(), DEDO);
      clique(assistiva);
      expect(aoClicar).toHaveBeenCalledTimes(3);
      clique(DEDO);
      expect(aoClicar).toHaveBeenCalledTimes(3);
      clique(assistiva);
      expect(aoClicar).toHaveBeenCalledTimes(4);
    });

    it("o clique barrado gasta a soltura: o seguinte, que não diz de quem é, já vale", async () => {
      const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      clicarEmBaixo(NO_ITEM, DEDO);
      expect(aoClicar).not.toHaveBeenCalled();
      clique({});
      expect(aoClicar).toHaveBeenCalledOnce();
    });

    it("nem outro ponteiro, que aperta entre a saída do dedo e o clique dele, muda isso", async () => {
      const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      fireEvent.pointerDown(deBaixo(), { ...NO_ITEM, ...DEDO });
      fireEvent.pointerUp(deBaixo(), DEDO);
      passar(500);
      fireEvent.pointerDown(deBaixo(), MOUSE);
      clique(DEDO);
      expect(aoClicar).not.toHaveBeenCalled();
      fireEvent.pointerUp(deBaixo(), MOUSE);
      clique(MOUSE);
      expect(aoClicar).toHaveBeenCalledOnce();
    });

    it("nem outro que solta nesse instante: o clique diz de quem é", async () => {
      const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      const CANETA = { pointerId: 9, pointerType: "pen" };
      fireEvent.pointerDown(deBaixo(), { ...NO_ITEM, ...DEDO });
      fireEvent.pointerUp(deBaixo(), DEDO);
      fireEvent.pointerUp(deBaixo(), CANETA);
      clique(DEDO);
      expect(aoClicar).not.toHaveBeenCalled();
      clique(CANETA);
      expect(aoClicar).toHaveBeenCalledOnce();
    });

    it.each([
      ["que deu o clique", DEDO, () => [fireEvent.pointerUp(deBaixo(), DEDO), clique(DEDO)]],
      ["que não deu clique", DEDO, () => fireEvent.pointerUp(deBaixo(), DEDO)],
      ["interrompida", DEDO, () => fireEvent.pointerCancel(deBaixo(), DEDO)],
      ["solta fora da janela", MOUSE, () => {}],
    ])(
      "depois da pressão %s, os gestos seguintes valem, e nada fica ouvindo",
      async (_, ponteiro, acabar) => {
        const ouvir = vi.spyOn(window, "addEventListener");
        const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
        await clicar(item);
        fireEvent.pointerDown(deBaixo(), { ...NO_ITEM, ...ponteiro });
        acabar();
        expect(aoClicar).not.toHaveBeenCalled();
        passar(500);
        clicarEmBaixo();
        clicarEmBaixo();
        expect(aoClicar).toHaveBeenCalledTimes(2);
        const sinais = ouvir.mock.calls.flatMap(([, , como]) =>
          typeof como === "object" ? (como.signal ?? []) : [],
        );
        expect(sinais.map(({ aborted }) => aborted)).toEqual([true, true, true, true]);
      },
    );

    it("escolhido ao arrastar desde o botão e soltar no item, é igual", async () => {
      const { aoClicar, item, usuario } = await escolherENoMesmoInstante();
      await usuario.keyboard("{Escape}");
      await usuario.pointer({ keys: "[MouseLeft>]", target: botao() });
      expect(item).not.toBeInTheDocument();
      await usuario.pointer({ keys: "[/MouseLeft]", target: await screen.findByRole("menuitem") });
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();
      clicarEmBaixo();
      expect(aoClicar).not.toHaveBeenCalled();
      passar(500);
      clicarEmBaixo();
      expect(aoClicar).toHaveBeenCalledOnce();
    });

    // O segundo toque não cai no mesmo ponto: até meia altura do item além da borda, ainda é ele.
    it.each([
      ["acima do item e à esquerda dele", 84, 184, 0],
      ["abaixo e à direita", 267, 247, 0],
      ["longe, à esquerda", 83, 210, 1],
      ["longe, à direita", 268, 210, 1],
      ["longe, acima", 120, 183, 1],
      ["longe, abaixo", 120, 248, 1],
    ])("%s", async (_, clientX, clientY, vezes) => {
      const { aoClicar, clicar, item } = await escolherENoMesmoInstante();
      await clicar(item);
      clicarEmBaixo({ clientX, clientY });
      expect(aoClicar).toHaveBeenCalledTimes(vezes);
    });

    it("escolhido pelo teclado, o clique ali vale na hora", async () => {
      const { aoClicar, item, usuario } = await escolherENoMesmoInstante();
      item.focus();
      await usuario.keyboard("{Enter}");
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();
      clicarEmBaixo();
      expect(aoClicar).toHaveBeenCalledOnce();
    });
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
