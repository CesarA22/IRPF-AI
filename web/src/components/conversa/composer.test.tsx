import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";
import { renderizar } from "@/test/render";
import { Composer } from "./composer";

function ComEstado({
  aoEnviar,
  ...resto
}: { aoEnviar: (pergunta: string) => void } & Partial<ComponentProps<typeof Composer>>) {
  const [valor, setValor] = useState("");
  return <Composer valor={valor} aoMudar={setValor} aoEnviar={aoEnviar} {...resto} />;
}

const LEMBRETE = /Toda resposta cita as fontes/;

describe("Composer", () => {
  it("envia com Enter a pergunta sem espaços nas pontas", async () => {
    const aoEnviar = vi.fn();
    renderizar(<ComEstado aoEnviar={aoEnviar} />);
    await userEvent.type(screen.getByLabelText("Pergunta"), "  Que documentos faltam?  {Enter}");
    expect(aoEnviar).toHaveBeenCalledExactlyOnceWith("Que documentos faltam?");
  });

  it("quebra a linha com Shift+Enter, sem enviar", async () => {
    const aoEnviar = vi.fn();
    renderizar(<ComEstado aoEnviar={aoEnviar} />);
    const campo = screen.getByLabelText("Pergunta");
    await userEvent.type(campo, "linha 1{Shift>}{Enter}{/Shift}linha 2");
    expect(aoEnviar).not.toHaveBeenCalled();
    expect(campo).toHaveValue("linha 1\nlinha 2");
  });

  it("não envia pergunta vazia nem só com espaços", async () => {
    const aoEnviar = vi.fn();
    renderizar(<ComEstado aoEnviar={aoEnviar} />);
    const enviar = screen.getByRole("button", { name: "Enviar pergunta" });
    expect(enviar).toBeDisabled();

    await userEvent.type(screen.getByLabelText("Pergunta"), "   {Enter}");
    expect(aoEnviar).not.toHaveBeenCalled();
    expect(enviar).toBeDisabled();
  });

  it("envia pelo botão", async () => {
    const aoEnviar = vi.fn();
    renderizar(<ComEstado aoEnviar={aoEnviar} />);
    await userEvent.type(screen.getByLabelText("Pergunta"), "Quais itens estão sem documento?");
    await userEvent.click(screen.getByRole("button", { name: "Enviar pergunta" }));
    expect(aoEnviar).toHaveBeenCalledExactlyOnceWith("Quais itens estão sem documento?");
  });

  it("ocupado: dá para escrever a próxima pergunta, mas Enter e o botão não enviam", async () => {
    const aoEnviar = vi.fn();
    renderizar(<ComEstado aoEnviar={aoEnviar} ocupado />);
    const campo = screen.getByLabelText("Pergunta");
    await userEvent.type(campo, "E os imóveis?{Enter}");

    expect(aoEnviar).not.toHaveBeenCalled();
    expect(campo).toHaveValue("E os imóveis?");
    expect(screen.getByRole("button", { name: "Enviar pergunta" })).toBeDisabled();
  });

  it("sem aviso, o lembrete fica sob o campo; com aviso, é ele que aparece", () => {
    const { rerender } = renderizar(<ComEstado aoEnviar={vi.fn()} />);
    expect(screen.getByText(LEMBRETE)).toBeInTheDocument();

    rerender(<ComEstado aoEnviar={vi.fn()} aviso={<p role="alert">Sem conexão.</p>} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Sem conexão.");
    expect(screen.queryByText(LEMBRETE)).not.toBeInTheDocument();
  });

  describe("com uma resposta em andamento que dá para parar", () => {
    it("o botão vira Parar, e Esc no campo também interrompe", async () => {
      const aoEnviar = vi.fn();
      const aoParar = vi.fn();
      renderizar(<ComEstado aoEnviar={aoEnviar} ocupado aoParar={aoParar} />);
      expect(screen.queryByRole("button", { name: "Enviar pergunta" })).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole("button", { name: "Parar resposta" }));
      expect(aoParar).toHaveBeenCalledTimes(1);

      await userEvent.type(screen.getByLabelText("Pergunta"), "E os imóveis?{Escape}");
      expect(aoParar).toHaveBeenCalledTimes(2);
      expect(screen.getByLabelText("Pergunta")).toHaveValue("E os imóveis?");
      expect(aoEnviar).not.toHaveBeenCalled();
    });

    it("o segundo clique de um clique duplo não interrompe o que acabou de ser enviado", async () => {
      const aoParar = vi.fn();
      renderizar(<ComEstado aoEnviar={vi.fn()} ocupado aoParar={aoParar} />);
      await userEvent.dblClick(screen.getByRole("button", { name: "Parar resposta" }));
      expect(aoParar).toHaveBeenCalledTimes(1);
    });

    it("a dica do teclado passa a ser a do Esc", () => {
      const { rerender } = renderizar(<ComEstado aoEnviar={vi.fn()} />);
      expect(screen.getByText(/quebra a linha/)).toBeInTheDocument();
      expect(screen.queryByText(/interrompe/)).not.toBeInTheDocument();

      rerender(<ComEstado aoEnviar={vi.fn()} ocupado aoParar={vi.fn()} />);
      expect(screen.getByText(/interrompe/)).toBeInTheDocument();
      expect(screen.queryByText(/quebra a linha/)).not.toBeInTheDocument();
    });

    it("quando a resposta termina com o foco no botão, o foco volta ao campo", () => {
      const { rerender } = renderizar(<ComEstado aoEnviar={vi.fn()} ocupado aoParar={vi.fn()} />);
      screen.getByRole("button", { name: "Parar resposta" }).focus();

      rerender(<ComEstado aoEnviar={vi.fn()} />);
      expect(screen.getByRole("button", { name: "Enviar pergunta" })).toBeDisabled();
      expect(screen.getByLabelText("Pergunta")).toHaveFocus();
    });

    it("se o foco já saiu do botão quando a resposta termina, ele fica onde a pessoa o pôs", () => {
      const { rerender } = renderizar(
        <>
          <ComEstado aoEnviar={vi.fn()} ocupado aoParar={vi.fn()} />
          <a href="#fontes">Fontes</a>
        </>,
      );
      // O navegador não avisa quando tira o foco de um botão que ficou desabilitado: o composer
      // pode achar que o foco ainda está no botão quando a pessoa já o levou a outro lugar.
      fireEvent.focus(screen.getByRole("button", { name: "Parar resposta" }));
      screen.getByRole("link", { name: "Fontes" }).focus();

      rerender(
        <>
          <ComEstado aoEnviar={vi.fn()} />
          <a href="#fontes">Fontes</a>
        </>,
      );
      expect(screen.getByRole("link", { name: "Fontes" })).toHaveFocus();
    });

    it("durante uma composição (IME), nem o Enter envia nem o Esc interrompe", () => {
      const aoEnviar = vi.fn();
      const aoParar = vi.fn();
      const { rerender } = renderizar(<ComEstado aoEnviar={aoEnviar} />);
      fireEvent.change(screen.getByLabelText("Pergunta"), { target: { value: "にほん" } });
      fireEvent.keyDown(screen.getByLabelText("Pergunta"), { key: "Enter", isComposing: true });
      expect(aoEnviar).not.toHaveBeenCalled();

      rerender(<ComEstado aoEnviar={aoEnviar} ocupado aoParar={aoParar} />);
      fireEvent.keyDown(screen.getByLabelText("Pergunta"), { key: "Escape", isComposing: true });
      expect(aoParar).not.toHaveBeenCalled();
      fireEvent.keyDown(screen.getByLabelText("Pergunta"), { key: "Escape" });
      expect(aoParar).toHaveBeenCalledTimes(1);
    });

    it("sem resposta em andamento, Esc não faz nada", async () => {
      const aoParar = vi.fn();
      renderizar(<ComEstado aoEnviar={vi.fn()} aoParar={aoParar} />);
      await userEvent.type(screen.getByLabelText("Pergunta"), "x{Escape}");
      expect(aoParar).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Enviar pergunta" })).toBeEnabled();
    });
  });
});
