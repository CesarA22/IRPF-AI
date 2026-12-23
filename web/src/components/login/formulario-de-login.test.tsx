import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderToString } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SENHA_MOCK, USUARIO_MOCK } from "../../../mocks/handlers.ts";
import { renderizar } from "@/test/render";
import { handlers, servidor } from "@/test/servidor";
import { FormularioDeLogin } from "./formulario-de-login";

const router = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

beforeEach(() => {
  router.replace.mockReset();
  servidor.use(...handlers()); // contador de tentativas zerado a cada teste
});

// Sem pausa entre as teclas: com seis tentativas seguidas, a pausa padrão estoura o prazo do teste
// em máquina carregada.
const teclado = userEvent.setup({ delay: null });

async function tentar(usuario: string, senha: string) {
  await teclado.clear(screen.getByLabelText("Usuário"));
  await teclado.type(screen.getByLabelText("Usuário"), usuario);
  await teclado.clear(screen.getByLabelText("Senha"));
  await teclado.type(screen.getByLabelText("Senha"), senha);
  await teclado.click(screen.getByRole("button", { name: "Entrar" }));
}

describe("FormularioDeLogin", () => {
  it("declara method post: um envio nativo do navegador nunca põe a senha na URL", () => {
    const { container } = renderizar(<FormularioDeLogin />);
    expect(container.querySelector("form")).toHaveAttribute("method", "post");
  });

  it("no HTML que vem do servidor o botão está desabilitado, até a tela responder", () => {
    const html = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <FormularioDeLogin />
      </QueryClientProvider>,
    );
    expect(html).toMatch(/<form[^>]*method="post"/);
    expect(html).toMatch(/<button[^>]*\sdisabled=""[^>]*>Entrar<\/button>/);
  });

  it("depois de hidratada, a tela libera o botão", () => {
    renderizar(<FormularioDeLogin />);
    expect(screen.getByRole("button", { name: "Entrar" })).toBeEnabled();
  });

  it("entra e vai para o início", async () => {
    renderizar(<FormularioDeLogin />);
    await tentar(USUARIO_MOCK, SENHA_MOCK);
    await vi.waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith("/"));
    expect(screen.getByRole("alert")).toBeEmptyDOMElement();
  });

  it("avisa credenciais incorretas sem dizer qual campo errou", async () => {
    renderizar(<FormularioDeLogin />);
    await tentar(USUARIO_MOCK, "errada");
    expect(await screen.findByText("Usuário ou senha incorretos.")).toHaveAttribute("role", "alert");
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("informa a espera quando há tentativas demais", async () => {
    renderizar(<FormularioDeLogin />);
    for (let i = 0; i < 5; i += 1) {
      await tentar(USUARIO_MOCK, `errada-${i}`);
      await screen.findByText("Usuário ou senha incorretos.");
    }
    await tentar(USUARIO_MOCK, SENHA_MOCK);
    expect(await screen.findByText("Muitas tentativas. Tente de novo em 30 s.")).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("usa os campos certos para o gerenciador de senhas", () => {
    renderizar(<FormularioDeLogin />);
    expect(screen.getByLabelText("Usuário")).toHaveAttribute("autocomplete", "username");
    expect(screen.getByLabelText("Senha")).toHaveAttribute("autocomplete", "current-password");
    expect(screen.getByLabelText("Senha")).toHaveAttribute("type", "password");
  });
});
