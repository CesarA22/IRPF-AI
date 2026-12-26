import { act, fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ouvirAnuncios, regiaoDeAnuncios, renderizar } from "@/test/render";
import { useAnunciar } from "./anuncios";

function Botoes() {
  const anunciar = useAnunciar();
  const resposta = () => anunciar("Resposta recebida.");
  const link = () => anunciar("Link copiado.");
  return (
    <>
      <button onClick={resposta}>Resposta</button>
      <button onClick={link}>Link</button>
      <button onClick={() => [resposta(), link()]}>Os dois</button>
    </>
  );
}

describe("ProvedorDeAnuncios", () => {
  it("a região já está na página, vazia, e o aviso entra nela", async () => {
    renderizar(<Botoes />);
    const regiao = regiaoDeAnuncios();
    expect(regiao).toBeEmptyDOMElement();
    expect(regiao).toHaveAttribute("aria-live", "polite");

    await userEvent.click(screen.getByRole("button", { name: "Resposta" }));
    expect(regiaoDeAnuncios()).toBe(regiao);
    expect(regiao).toHaveTextContent(/^Resposta recebida\.$/);
  });

  it("o mesmo aviso duas vezes seguidas é dito duas vezes", async () => {
    renderizar(<Botoes />);
    const ouvidos = ouvirAnuncios();
    for (const nome of ["Resposta", "Resposta", "Link"]) {
      await userEvent.click(screen.getByRole("button", { name: nome }));
    }
    expect(ouvidos).toEqual(["Resposta recebida.", "Resposta recebida.", "Link copiado."]);
  });

  it("dois avisos no mesmo instante são ditos, e só o que entra é lido", async () => {
    renderizar(<Botoes />);
    const ouvidos = ouvirAnuncios();
    await userEvent.click(screen.getByRole("button", { name: "Os dois" }));
    expect(ouvidos).toEqual(["Resposta recebida.", "Link copiado."]);
    // Sem isto, o `status` manda reler a região inteira a cada aviso.
    expect(regiaoDeAnuncios()).toHaveAttribute("aria-atomic", "false");
  });

  it("o que já foi dito sai da página, e o que veio depois tem o tempo dele", () => {
    vi.useFakeTimers();
    renderizar(<Botoes />);
    fireEvent.click(screen.getByRole("button", { name: "Resposta" }));
    act(() => void vi.advanceTimersByTime(4_000));
    fireEvent.click(screen.getByRole("button", { name: "Link" }));
    act(() => void vi.advanceTimersByTime(2_000));
    expect(regiaoDeAnuncios()).toHaveTextContent(/^Link copiado\.$/);
    act(() => void vi.advanceTimersByTime(4_000));
    expect(regiaoDeAnuncios()).toBeEmptyDOMElement();
  });
});
