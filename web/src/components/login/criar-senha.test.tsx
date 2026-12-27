import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { renderToString } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CSRF_MOCK, SENHA_COMUM_MOCK, SENHA_TEMPORARIA_MOCK, USUARIO_MOCK } from "../../../mocks/handlers.ts";
import { ProvedorDeAnuncios } from "@/components/shell/anuncios";
import { api, irParaLogin } from "@/lib/api/cliente";
import { anotarPedidos, erro, segurar } from "@/test/barra";
import { ouvirAnuncios, renderizar } from "@/test/render";
import { handlers, servidor } from "@/test/servidor";
import { FormularioDeLogin } from "./formulario-de-login";

const router = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock(import("@/lib/api/cliente"), async (original) => ({ ...(await original()), irParaLogin: vi.fn() }));

/** Uma conta do mock que ainda está com a senha que veio de quem administra. */
const USUARIO = `${USUARIO_MOCK}+nova-ana`;
const BOA = "um gato dorme na varanda";
const TROCAR = "POST /api/v1/sessao/senha";
const REGRA = "Pelo menos 15 caracteres. Uma frase com espaços serve.";
const CURTA = "Use pelo menos 15 caracteres, e pelo menos 8 que não sejam espaços.";
const DIFERENTES = "As duas senhas não são iguais.";
const EM_DUVIDA = "Não foi possível confirmar a troca, e a senha pode já ser a nova. Tente de novo.";
const TERMINOU = "A sessão terminou. Se a senha nova não servir, entre com a temporária.";

const teclado = userEvent.setup({ delay: null });

beforeEach(() => {
  router.replace.mockReset();
  vi.mocked(irParaLogin).mockClear();
  servidor.use(...handlers("sempre", { usuario: USUARIO }));
});

const temporaria = () => screen.getByLabelText("Senha temporária");
const nova = () => screen.getByLabelText("Senha nova");
const repetida = () => screen.getByLabelText("Repita a senha nova");
const salvar = () => screen.getByRole("button", { name: "Salvar e continuar" });
const ajudaDe = (campo: Element) =>
  document.getElementById(campo.getAttribute("aria-describedby")!)!.textContent;

async function entrar(senha = SENHA_TEMPORARIA_MOCK) {
  await teclado.type(screen.getByLabelText("Usuário"), USUARIO);
  await teclado.type(screen.getByLabelText("Senha"), senha);
  await teclado.click(screen.getByRole("button", { name: "Entrar" }));
}
async function entrarComATemporaria() {
  renderizar(<FormularioDeLogin />);
  await entrar();
  await screen.findByRole("heading", { name: "Crie a sua senha" });
}
/** Abre a tela de quem recarregou a página antes de criar a senha. */
async function recarregar() {
  renderizar(<FormularioDeLogin criando />);
  await waitFor(() => expect(document.querySelector("[name=usuario]")).toHaveValue(USUARIO));
}
async function escrever(senha: string, outra = senha) {
  await teclado.clear(nova());
  await teclado.type(nova(), senha);
  await teclado.clear(repetida());
  await teclado.type(repetida(), outra);
}

describe("entrar com a senha temporária", () => {
  it("pede a senha nova, e o app só abre depois dela", async () => {
    const corpos: unknown[] = [];
    servidor.events.on("request:start", async ({ request }) => {
      if (request.url.endsWith("/sessao/senha")) corpos.push(await request.clone().json());
    });
    await entrarComATemporaria();
    expect(nova()).toHaveFocus();
    expect(screen.queryByLabelText("Senha temporária")).not.toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();

    await escrever(BOA);
    await teclado.keyboard("{Enter}");
    await waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith("/"));
    expect(corpos).toEqual([{ senha_atual: SENHA_TEMPORARIA_MOCK, senha_nova: BOA }]);
    // Até a página trocar, o botão não volta a salvar.
    expect(screen.getByRole("button", { name: "Salvando…" })).toHaveAttribute("aria-disabled", "true");
  });

  it("a sessão que vem depois é outra: o próximo pedido já leva o token dela", async () => {
    await entrarComATemporaria();
    await escrever(BOA);
    await teclado.click(salvar());
    await waitFor(() => expect(router.replace).toHaveBeenCalled());
    let token: string | null = null;
    servidor.use(
      http.delete("*/v1/sessao", ({ request }) => {
        token = request.headers.get("x-csrf-token");
        return new HttpResponse(null, { status: 204 });
      }),
    );
    await api("/v1/sessao", { method: "DELETE" });
    expect(token).toBe(`${CSRF_MOCK}-1`);
  });

  it("vencida, o login diz a quem pedir outra", async () => {
    servidor.use(http.post("*/v1/sessao", () => erro(401, "senha_temporaria_expirada")));
    renderizar(<FormularioDeLogin />);
    await entrar();
    expect(
      await screen.findByText("A senha temporária venceu. Peça outra a quem administra as contas."),
    ).toHaveAttribute("role", "alert");
    expect(screen.getByRole("heading", { name: "Entrar" })).toBeInTheDocument();
  });
});

describe("a conferência antes do envio", () => {
  it("enquanto a pessoa escreve, diz quanto falta; o erro só vem quando ela sai do campo", async () => {
    await entrarComATemporaria();
    expect(nova()).toHaveAccessibleDescription(REGRA);
    await teclado.type(nova(), "abcd");
    expect(nova()).toHaveAccessibleDescription("Faltam 11 caracteres.");
    await teclado.type(nova(), "efghijklmn");
    expect(nova()).toHaveAccessibleDescription("Falta 1 caractere.");
    expect(nova()).not.toHaveAttribute("aria-invalid");

    await teclado.tab();
    expect(nova()).toHaveAccessibleDescription(CURTA);
    expect(nova()).toHaveAttribute("aria-invalid", "true");
    await teclado.type(nova(), "o");
    expect(nova()).toHaveAccessibleDescription("Tamanho suficiente.");
    expect(nova()).not.toHaveAttribute("aria-invalid");
  });

  it("quem passa pelo campo sem escrever não vê erro", async () => {
    await entrarComATemporaria();
    await teclado.tab();
    await teclado.tab();
    expect(nova()).toHaveAccessibleDescription(REGRA);
    expect(repetida()).toHaveAccessibleDescription("");
  });

  it.each([
    ["só espaços", " ".repeat(20), CURTA],
    ["longa demais", "ab ".repeat(43), "Use até 128 caracteres."],
    ["com o nome", "Helena Prado 2026", "A senha não pode ter o seu nome nem o seu usuário."],
    ["com o usuário", `${USUARIO} 2026`, "A senha não pode ter o seu nome nem o seu usuário."],
    [
      "com a temporária dentro",
      `x ${SENHA_TEMPORARIA_MOCK} x`,
      "A senha nova não pode ser a temporária nem conter a temporária.",
    ],
    [
      "com um caractere de controle",
      "um gato dorme\tna varanda",
      "Há um caractere que a senha não aceita. Digite de novo, sem colar.",
    ],
  ])("%s: não é enviada, e o campo diz por quê", async (_, senha, porque) => {
    const pedidos = anotarPedidos();
    await entrarComATemporaria();
    fireEvent.change(nova(), { target: { value: senha } });
    fireEvent.change(repetida(), { target: { value: senha } });
    await teclado.click(salvar());
    expect(nova()).toHaveFocus();
    expect(nova()).toHaveAccessibleDescription(porque);
    expect(pedidos).not.toContain(TROCAR);
  });

  it("a repetição diferente é dita, e deixa de ser enquanto a nova muda", async () => {
    const pedidos = anotarPedidos();
    await entrarComATemporaria();
    await escrever(BOA, `${BOA}s`);
    await teclado.click(salvar());
    expect(repetida()).toHaveFocus();
    expect(repetida()).toHaveAccessibleDescription(DIFERENTES);
    await teclado.type(nova(), "s");
    expect(repetida()).not.toHaveAttribute("aria-invalid");
    await teclado.click(salvar());
    await waitFor(() => expect(router.replace).toHaveBeenCalled());
    expect(pedidos.filter((pedido) => pedido === TROCAR)).toHaveLength(1);
  });

  it("quem envia de dentro do campo errado ouve o motivo, uma vez", async () => {
    await entrarComATemporaria();
    const ouvidos = ouvirAnuncios();
    await escrever(BOA, "outra");
    await teclado.keyboard("{Enter}");
    expect(repetida()).toHaveFocus();
    await waitFor(() => expect(ouvidos).toEqual([DIFERENTES]));
    // Quem é levado a outro campo ouve o motivo com ele.
    fireEvent.change(nova(), { target: { value: "curta" } });
    await teclado.keyboard("{Enter}");
    expect(nova()).toHaveFocus();
    expect(ouvidos).toEqual([DIFERENTES]);
  });

  it("mostrar e ocultar valem para todos os campos", async () => {
    await recarregar();
    const tipos = () => [temporaria(), nova(), repetida()].map((campo) => campo.getAttribute("type"));
    expect(tipos()).toEqual(["password", "password", "password"]);
    await teclado.click(screen.getByRole("button", { name: "Mostrar as senhas" }));
    expect(tipos()).toEqual(["text", "text", "text"]);
    await teclado.click(screen.getByRole("button", { name: "Ocultar as senhas" }));
    expect(tipos()).toEqual(["password", "password", "password"]);
  });
});

describe("o que a API responde", () => {
  it("a senha comum só ela conhece: o campo diz, e o motivo vale para aquele texto", async () => {
    await entrarComATemporaria();
    await escrever(SENHA_COMUM_MOCK);
    const COMUM = "É fácil de adivinhar. Escolha outra, como uma frase que só você usaria.";
    // É com o motivo que o leitor de tela lê o campo: ele já está lá quando o foco chega.
    const aoChegar: (string | null)[] = [];
    nova().addEventListener("focus", () => aoChegar.push(ajudaDe(nova())));
    await teclado.click(salvar());
    await waitFor(() => expect(nova()).toHaveFocus());
    expect(aoChegar).toEqual([COMUM]);
    await teclado.type(nova(), "s");
    expect(nova()).toHaveAccessibleDescription("Tamanho suficiente.");
    await teclado.type(nova(), "{Backspace}");
    await teclado.tab();
    expect(nova()).toHaveAccessibleDescription(COMUM);
    expect(screen.getByRole("alert")).toBeEmptyDOMElement();
  });

  it.each([
    ["com tentativas demais", () => muitasTentativas(), "Muitas tentativas. Tente de novo em 30 s."],
    ["sem resposta", () => HttpResponse.error(), EM_DUVIDA],
    ["com erro do servidor", () => erro(502, "api_indisponivel"), EM_DUVIDA],
    [
      "com uma recusa que a tela não conhece",
      () => erro(409, "outra_coisa"),
      "Não foi possível trocar a senha agora. Tente de novo em instantes.",
    ],
  ])("%s, a tela diz e a pessoa tenta de novo com o que já escreveu", async (_, resposta, texto) => {
    await entrarComATemporaria();
    servidor.use(http.post("*/v1/sessao/senha", resposta, { once: true }));
    await escrever(BOA);
    await teclado.click(salvar());
    expect(await screen.findByText(texto)).toHaveAttribute("role", "alert");
    // O foco não se perde com o botão ocupado.
    expect(salvar()).toHaveFocus();
    await teclado.keyboard("{Enter}");
    await waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith("/"));
  });

  it("a sessão terminou: volta ao login, que diz por quê", async () => {
    await entrarComATemporaria();
    servidor.use(http.post("*/v1/sessao/senha", () => erro(401, "sessao_necessaria"), { once: true }));
    await escrever(BOA);
    await teclado.click(salvar());
    expect(await screen.findByRole("heading", { name: "Entrar" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(TERMINOU);
    await entrar("errada");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Usuário ou senha incorretos."));
  });

  it("a troca já estava feita: o app não abre, porque a senha que vale pode não ser esta", async () => {
    await entrarComATemporaria();
    servidor.use(http.post("*/v1/sessao/senha", () => erro(403, "senha_atual_incorreta"), { once: true }));
    await escrever(BOA);
    await teclado.click(salvar());
    expect(await screen.findByRole("heading", { name: "Entrar" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "A senha temporária não vale mais. Entre com a que você criou ou com a última que recebeu.",
    );
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("dois envios no mesmo instante são um pedido", async () => {
    const pedidos = anotarPedidos();
    await entrarComATemporaria();
    await escrever(BOA);
    const formulario = screen.getByRole("form", { name: "Crie a sua senha" });
    fireEvent.submit(formulario);
    fireEvent.submit(formulario);
    await waitFor(() => expect(router.replace).toHaveBeenCalled());
    expect(pedidos.filter((pedido) => pedido === TROCAR)).toHaveLength(1);
  });
});

describe("a página recarregada antes da troca", () => {
  it("pede também a temporária, e diz se ela não confere", async () => {
    await recarregar();
    expect(temporaria()).toHaveFocus();
    await teclado.type(temporaria(), "uma-temporaria-errada");
    await escrever(BOA);
    await teclado.click(salvar());
    await waitFor(() => expect(temporaria()).toHaveFocus());
    expect(temporaria()).toHaveAccessibleDescription(
      "Não confere. Se você já criou a sua senha, saia e entre com ela.",
    );
    expect(router.replace).not.toHaveBeenCalled();

    await teclado.clear(temporaria());
    expect(temporaria()).toHaveAccessibleDescription("");
    await teclado.type(temporaria(), `${SENHA_TEMPORARIA_MOCK}{Enter}`);
    await waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith("/"));
  });

  it("quem não precisa dela vai para o app", async () => {
    servidor.use(...handlers());
    renderizar(<FormularioDeLogin criando />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith("/"));
  });

  it("com a sessão terminada, o login também diz por quê", async () => {
    await recarregar();
    servidor.use(http.post("*/v1/sessao/senha", () => erro(401, "sessao_necessaria"), { once: true }));
    await teclado.type(temporaria(), SENHA_TEMPORARIA_MOCK);
    await escrever(BOA);
    await teclado.click(salvar());
    expect(await screen.findByRole("heading", { name: "Entrar" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(TERMINOU);
  });

  it("no HTML que vem do servidor nada envia ainda, e o envio do navegador não poria a senha na URL", () => {
    const html = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <ProvedorDeAnuncios>
          <FormularioDeLogin criando />
        </ProvedorDeAnuncios>
      </QueryClientProvider>,
    );
    expect(html).toMatch(/<form[^>]*method="post"/);
    expect(html).toMatch(/<button[^>]*\sdisabled=""[^>]*>Salvar e continuar<\/button>/);
  });

  it("os campos são os que o gerenciador de senhas procura", async () => {
    await recarregar();
    const autocomplete = (campo: Element) => campo.getAttribute("autocomplete");
    expect([temporaria(), nova(), repetida()].map(autocomplete)).toEqual([
      "current-password",
      "new-password",
      "new-password",
    ]);
    expect(document.querySelector("[autocomplete=username]")).toHaveValue(USUARIO);
  });
});

describe("sair sem criar a senha", () => {
  it("encerra a sessão e vai ao login", async () => {
    await recarregar();
    await teclado.click(screen.getByRole("button", { name: "Sair" }));
    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("se não deu, a tela diz no lugar do que dizia antes, e dá para tentar de novo", async () => {
    await entrarComATemporaria();
    servidor.use(
      http.post("*/v1/sessao/senha", () => HttpResponse.error(), { once: true }),
      http.delete("*/v1/sessao", () => HttpResponse.error(), { once: true }),
    );
    await escrever(BOA);
    await teclado.click(salvar());
    await screen.findByText(EM_DUVIDA);
    await teclado.click(screen.getByRole("button", { name: "Sair" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Não foi possível sair. Tente de novo."),
    );
    await teclado.click(screen.getByRole("button", { name: "Sair" }));
    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("com a troca no ar, espera", async () => {
    const pedidos = anotarPedidos();
    await entrarComATemporaria();
    const soltar = segurar("post", "*/v1/sessao/senha");
    await escrever(BOA);
    await teclado.click(salvar());
    await screen.findByRole("button", { name: "Salvando…" });
    await teclado.click(screen.getByRole("button", { name: "Sair" }));
    soltar();
    await waitFor(() => expect(router.replace).toHaveBeenCalled());
    expect(pedidos).not.toContain("DELETE /api/v1/sessao");
  });
});

function muitasTentativas() {
  const corpo = { error: { code: "muitas_tentativas", message: "Muitas tentativas." } };
  return HttpResponse.json(corpo, { status: 429, headers: { "Retry-After": "30" } });
}
