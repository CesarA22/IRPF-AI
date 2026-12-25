import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ouvirAnuncios, regiaoDeAnuncios, renderizar } from "@/test/render";
import { useAnunciar } from "./anuncios";

function Botoes() {
  const anunciar = useAnunciar();
  return (
    <>
      <button onClick={() => anunciar("Resposta recebida.")}>Resposta</button>
      <button onClick={() => anunciar("Link copiado.")}>Link</button>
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

  it("o mesmo aviso duas vezes seguidas entra duas vezes, e só o último fica", async () => {
    renderizar(<Botoes />);
    const ouvidos = ouvirAnuncios();
    for (const nome of ["Resposta", "Resposta", "Link"]) {
      await userEvent.click(screen.getByRole("button", { name: nome }));
    }
    expect(ouvidos).toEqual(["Resposta recebida.", "Resposta recebida.", "Link copiado."]);
    expect(regiaoDeAnuncios()).toHaveTextContent(/^Link copiado\.$/);
  });
});
