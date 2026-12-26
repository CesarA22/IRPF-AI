import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ID_DEMO } from "../../../mocks/dados.ts";
import { CSRF_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf } from "@/lib/api/cliente";
import { anotarPedidos, linkDe, opcoesDe, tela, usuario } from "@/test/barra";
import { renderizar } from "@/test/render";
import { AGORA } from "@/test/servidor";

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useParams: () => ({}), useRouter: () => router }));

const NOME = "Tipos de ativo por contribuinte";

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(AGORA);
  definirCsrf(CSRF_MOCK);
});

describe("o atalho de nova conversa", () => {
  // O primeiro do arquivo também desenha a primeira tela, o que demora: com a máquina cheia, chegou a 3,5 s.
  it("sai do nome que a pessoa escrevia: ele é gravado, e a tela que abre pode ficar com o foco", async () => {
    const pedidos = anotarPedidos();
    renderizar(tela());
    await linkDe(NOME);
    await usuario.click(opcoesDe(NOME));
    await usuario.click(await screen.findByRole("menuitem", { name: "Renomear" }));
    const campo = await screen.findByRole("textbox", { name: "Nome da conversa" });
    await waitFor(() => expect(campo).toHaveFocus());
    await usuario.keyboard("Ativos por titular{Control>}{Shift>}o{/Shift}{/Control}");
    expect(document.body).toHaveFocus();
    expect(router.push).toHaveBeenCalledWith("/");
    expect(await linkDe("Ativos por titular")).toBeInTheDocument();
    expect(pedidos).toEqual([`PATCH /api/v1/conversas/${ID_DEMO}`]);
  }, 15_000);
});
