import { screen } from "@testing-library/react";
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
});
