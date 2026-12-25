import { createEvent, fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ComponentProps } from "react";
import { flushSync } from "react-dom";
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

  describe("limite de 2.000 caracteres da API", () => {
    const colar = async (texto: string) => {
      const aoEnviar = vi.fn();
      renderizar(<ComEstado aoEnviar={aoEnviar} />);
      const campo = screen.getByLabelText("Pergunta");
      await userEvent.click(campo);
      await userEvent.paste(texto);
      return { aoEnviar, campo, botao: screen.getByRole("button", { name: "Enviar pergunta" }) };
    };

    it("no limite, envia", async () => {
      const { aoEnviar, campo, botao } = await colar("a".repeat(2_000));
      expect(botao).toBeEnabled();
      expect(campo).not.toHaveAttribute("aria-invalid", "true");
      await userEvent.type(campo, "{Enter}");
      expect(aoEnviar).toHaveBeenCalledOnce();
    });

    it("acima dele, diz quanto passou e não envia, nem com Enter", async () => {
      const { aoEnviar, campo, botao } = await colar("a".repeat(2_431));
      expect(screen.getByText("Ela tem 2.431.")).toBeInTheDocument();
      expect(screen.queryByText(LEMBRETE)).not.toBeInTheDocument();
      expect(screen.getByRole("alert")).toHaveTextContent("A pergunta passou do limite de 2.000 caracteres.");
      expect(campo).toHaveAttribute("aria-invalid", "true");
      expect(campo).toHaveAccessibleDescription("A pergunta passou do limite de 2.000 caracteres.");
      expect(botao).toBeDisabled();
      await userEvent.type(campo, "{Enter}");
      expect(aoEnviar).not.toHaveBeenCalled();
    });

    it("o aviso da tela sai da vista, mas continua montado: a região dele não pode ir e voltar", async () => {
      renderizar(<ComEstado aoEnviar={vi.fn()} aviso={<p role="status" aria-label="Andamento" />} />);
      const regiao = screen.getByRole("status", { name: "Andamento" });
      await userEvent.click(screen.getByLabelText("Pergunta"));
      await userEvent.paste("a".repeat(2_001));
      expect(screen.getByRole("status", { name: "Andamento" })).toBe(regiao);
      expect(regiao.parentElement).toHaveClass("sr-only");
    });

    it("cortar o texto libera o envio", async () => {
      const { aoEnviar, campo } = await colar("a".repeat(2_001));
      await userEvent.type(campo, "{Backspace}");
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      await userEvent.type(campo, "{Enter}");
      expect(aoEnviar).toHaveBeenCalledOnce();
    });

    it("conta como a API: espaços nas pontas não contam, e um caractere de 32 bits conta uma vez", async () => {
      const { aoEnviar, campo } = await colar(`  ${"\u{1D7D8}".repeat(2_000)}  `);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      await userEvent.type(campo, "{Enter}");
      expect(aoEnviar).toHaveBeenCalledOnce();
    });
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

  it("clique duplo em enviar manda a pergunta uma vez só", async () => {
    // Aqui o composer segue livre depois do envio: o segundo clique cairia de novo no enviar.
    const aoEnviar = vi.fn();
    renderizar(<ComEstado aoEnviar={aoEnviar} />);
    await userEvent.type(screen.getByLabelText("Pergunta"), "Que documentos faltam?");
    await userEvent.dblClick(screen.getByRole("button", { name: "Enviar pergunta" }));
    expect(aoEnviar).toHaveBeenCalledExactlyOnceWith("Que documentos faltam?");
  });

  it("no botão de enviar, só o segundo clique de um clique duplo tem a ação padrão cancelada", () => {
    renderizar(<ComEstado aoEnviar={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Pergunta"), { target: { value: "Que documentos faltam?" } });
    const botao = screen.getByRole("button", { name: "Enviar pergunta" });
    for (const [detail, cancelada] of [
      [0, false], // teclado
      [1, false],
      [2, true],
      [3, true],
    ] as const) {
      const clique = createEvent.click(botao, { detail });
      fireEvent(botao, clique);
      expect(clique.defaultPrevented).toBe(cancelada);
    }
  });

  it("tecla presa no botão: só o primeiro Enter vale, nos dois papéis", () => {
    // Cada repetição do teclado seria um clique no papel que a anterior deixou: parar, enviar o
    // rascunho, parar de novo. O navegador só gera o clique se o keydown não for cancelado.
    const composer = (ocupado: boolean) => (
      <Composer valor="Rascunho" aoMudar={vi.fn()} aoEnviar={vi.fn()} ocupado={ocupado} aoParar={vi.fn()} />
    );
    const { rerender } = renderizar(composer(false));
    for (const ocupado of [false, true]) {
      rerender(composer(ocupado));
      const botao = screen.getByRole("button", { name: ocupado ? "Parar resposta" : "Enviar pergunta" });
      for (const repeat of [false, true]) {
        const tecla = createEvent.keyDown(botao, { key: "Enter", repeat });
        fireEvent(botao, tecla);
        expect(tecla.defaultPrevented).toBe(repeat);
      }
    }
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

    /**
     * Como nas telas, no navegador: parar tira o composer do estado ocupado ainda dentro do clique
     * (o aviso do turno chega antes de o navegador executar a ação padrão do botão).
     */
    function QueParaNaHora({ aoEnviar }: { aoEnviar: (pergunta: string) => void }) {
      const [valor, setValor] = useState("Rascunho da pergunta seguinte");
      const [ocupado, setOcupado] = useState(true);
      return (
        <Composer
          valor={valor}
          aoMudar={setValor}
          aoEnviar={aoEnviar}
          ocupado={ocupado}
          aoParar={() => flushSync(() => setOcupado(false))}
        />
      );
    }

    it("o clique em parar não envia o que está escrito no campo", async () => {
      // O botão volta a ser o de enviar dentro do próprio clique. Sem cancelar a ação padrão, o
      // navegador submete o formulário com o botão já no papel novo, e o rascunho sai sozinho.
      const aoEnviar = vi.fn();
      renderizar(<QueParaNaHora aoEnviar={aoEnviar} />);
      await userEvent.click(screen.getByRole("button", { name: "Parar resposta" }));

      expect(screen.getByRole("button", { name: "Enviar pergunta" })).toBeEnabled();
      expect(aoEnviar).not.toHaveBeenCalled();
      expect(screen.getByLabelText("Pergunta")).toHaveValue("Rascunho da pergunta seguinte");
    });

    it("o clique em parar cancela a ação padrão do botão, inclusive no segundo de um clique duplo", () => {
      renderizar(<ComEstado aoEnviar={vi.fn()} ocupado aoParar={vi.fn()} />);
      const botao = screen.getByRole("button", { name: "Parar resposta" });
      for (const detail of [1, 2]) {
        const clique = createEvent.click(botao, { detail });
        fireEvent(botao, clique);
        expect(clique.defaultPrevented).toBe(true);
      }
    });

    it("clique duplo em parar: o segundo clique, já no botão de enviar, não manda o rascunho", async () => {
      // O primeiro clique para, e o botão volta a ser o de enviar com o rascunho no campo.
      const aoEnviar = vi.fn();
      renderizar(<QueParaNaHora aoEnviar={aoEnviar} />);
      await userEvent.dblClick(screen.getByRole("button", { name: "Parar resposta" }));

      expect(screen.getByRole("button", { name: "Enviar pergunta" })).toBeEnabled();
      expect(aoEnviar).not.toHaveBeenCalled();
      expect(screen.getByLabelText("Pergunta")).toHaveValue("Rascunho da pergunta seguinte");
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
