import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  CSRF_MOCK,
  NOME_MOCK,
  SENHA_COMUM_MOCK,
  SENHA_MOCK,
  SENHA_TEMPORARIA_MOCK,
  USUARIO_MOCK,
} from "../../../mocks/handlers.ts";
import { TelaNovaConversa } from "@/components/conversa/tela-nova-conversa";
import { FormularioDeLogin } from "@/components/login/formulario-de-login";
import { api, irParaLogin } from "@/lib/api/cliente";
import { anotarPedidos, erro, linkDe, segurar, tela } from "@/test/barra";
import { ouvirAnuncios, renderizar } from "@/test/render";
import { handlers, servidor } from "@/test/servidor";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/",
  useParams: () => ({}),
}));
vi.mock(import("@/lib/api/cliente"), async (original) => ({ ...(await original()), irParaLogin: vi.fn() }));

/** Uma conta do mock que ainda está com a senha que veio de quem administra. */
const USUARIO = `${USUARIO_MOCK}+nova-ana`;
const BOA = "um gato dorme na varanda";
const TROCAR = "POST /api/v1/sessao/senha";
const REGRA = "Pelo menos 15 caracteres. Uma frase com espaços serve.";
const CURTA = "Use pelo menos 15 caracteres, e pelo menos 8 que não sejam espaços.";
const DIFERENTES = "As duas senhas não são iguais.";
const EM_DUVIDA = "Não foi possível confirmar, e a senha pode já ser a nova. Tente de novo.";

const teclado = userEvent.setup({ delay: null });

beforeEach(() => {
  window.localStorage.clear();
  router.replace.mockReset();
  router.push.mockReset();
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
const app = tela({ conversa: <TelaNovaConversa hora={9} /> });
const dialogo = () => screen.queryByRole("alertdialog", { name: "Crie a sua senha" });
const abriu = () => waitFor(() => expect(dialogo()).not.toBeInTheDocument());

/** Entra no login e segue para o app, como o roteador faria. */
async function chegarAoDialogo() {
  const { rerender, queryClient } = renderizar(<FormularioDeLogin />);
  await entrar();
  await waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith("/"));
  rerender(app);
  await screen.findByRole("alertdialog", { name: "Crie a sua senha" });
  return queryClient;
}
/** Chega ao diálogo e escreve nele a senha que recebeu. */
async function entrarComATemporaria() {
  await chegarAoDialogo();
  await teclado.type(temporaria(), SENHA_TEMPORARIA_MOCK);
  await teclado.click(nova());
}
/** Abre o app de quem recarregou a página antes de criar a senha. */
async function recarregar() {
  window.localStorage.setItem("irpf:trocar-senha", "sim");
  renderizar(app);
  await screen.findByRole("alertdialog", { name: "Crie a sua senha" });
}
/** O que a página pede à API, fora da sessão. */
function anotarDados(): string[] {
  const pedidos: string[] = [];
  servidor.events.on("request:start", ({ request }) => {
    const { pathname } = new URL(request.url);
    if (!pathname.startsWith("/api/v1/sessao")) pedidos.push(pathname);
  });
  return pedidos;
}
async function escrever(senha: string, outra = senha) {
  await teclado.clear(nova());
  await teclado.type(nova(), senha);
  await teclado.clear(repetida());
  await teclado.type(repetida(), outra);
}

describe("o primeiro acesso, com a senha temporária", () => {
  it("o app abre atrás do diálogo sem pedir nada, e só carrega depois da troca", async () => {
    const dados = anotarDados();
    const corpos: unknown[] = [];
    servidor.events.on("request:start", async ({ request }) => {
      if (request.url.endsWith("/sessao/senha")) corpos.push(await request.clone().json());
    });
    await chegarAoDialogo();
    expect(temporaria()).toHaveFocus();
    await teclado.type(temporaria(), SENHA_TEMPORARIA_MOCK);
    await escrever(BOA);
    expect(dados).toEqual([]);
    const ouvidos = ouvirAnuncios();
    await teclado.keyboard("{Enter}");
    await abriu();
    expect(corpos).toEqual([{ senha_atual: SENHA_TEMPORARIA_MOCK, senha_nova: BOA }]);
    expect(await linkDe("Pendências do dossiê CT-001")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveFocus();
    expect(ouvidos).toContain("Senha criada.");
    expect(window.localStorage).toHaveLength(0);
  });

  it("Esc, o clique fora e os atalhos do app não o fecham nem tiram o foco dele", async () => {
    await entrarComATemporaria();
    await teclado.keyboard("{Escape}{Control>}k{/Control}{Control>}{Shift>}o{/Shift}{/Control}");
    await teclado.click(dialogo()!.parentElement!);
    expect(dialogo()).toBeInTheDocument();
    expect(nova()).toHaveFocus();
    expect(router.push).not.toHaveBeenCalled();
  });

  it("a senha com que a pessoa entrou não fica no cache, nem depois de uma recusa", async () => {
    const queryClient = await chegarAoDialogo();
    const guardado = () =>
      JSON.stringify(
        [
          queryClient.getQueryCache().getAll(),
          queryClient.getMutationCache().getAll(),
          { ...window.localStorage, ...window.sessionStorage },
        ].map((parte) => (Array.isArray(parte) ? parte.map(({ state }) => state) : parte)),
      );
    expect(guardado()).toContain(USUARIO);
    expect(guardado()).not.toContain(SENHA_TEMPORARIA_MOCK);
    expect(temporaria()).toHaveValue("");

    await teclado.type(temporaria(), SENHA_TEMPORARIA_MOCK);
    await escrever(SENHA_COMUM_MOCK);
    await teclado.click(salvar());
    await waitFor(() => expect(nova()).toHaveFocus());
    for (const senha of [SENHA_TEMPORARIA_MOCK, SENHA_COMUM_MOCK]) expect(guardado()).not.toContain(senha);
  });

  it("a sessão que vem depois é outra: o próximo pedido já leva o token dela", async () => {
    await entrarComATemporaria();
    await escrever(BOA);
    await teclado.click(salvar());
    await abriu();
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
  });

  it("quem já tem a sua senha não vê o diálogo", async () => {
    servidor.use(...handlers());
    renderizar(app);
    expect(await linkDe("Pendências do dossiê CT-001")).toBeInTheDocument();
    expect(dialogo()).not.toBeInTheDocument();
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
    expect(repetida()).not.toHaveAttribute("aria-invalid");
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
    await abriu();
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
    await abriu();
  });

  it("a sessão terminou: volta ao login", async () => {
    await entrarComATemporaria();
    servidor.use(http.post("*/v1/sessao/senha", () => erro(401, "sessao_necessaria"), { once: true }));
    await escrever(BOA);
    await teclado.click(salvar());
    await waitFor(() => expect(irParaLogin).toHaveBeenCalledOnce());
  });

  it("dois envios no mesmo instante são um pedido", async () => {
    const pedidos = anotarPedidos();
    await entrarComATemporaria();
    await escrever(BOA);
    const formulario = nova().closest("form")!;
    fireEvent.submit(formulario);
    fireEvent.submit(formulario);
    await abriu();
    expect(pedidos.filter((pedido) => pedido === TROCAR)).toHaveLength(1);
  });
});

describe("a página recarregada antes da troca", () => {
  it("continua no diálogo, que diz se a temporária não confere", async () => {
    const dados = anotarDados();
    await recarregar();
    expect(temporaria()).toHaveFocus();
    expect(dados).toEqual([]);
    await teclado.type(temporaria(), "uma-temporaria-errada");
    await escrever(BOA);
    await teclado.click(salvar());
    await waitFor(() => expect(temporaria()).toHaveFocus());
    expect(temporaria()).toHaveAccessibleDescription(
      "Não confere. Se você já criou a sua senha, saia e entre com ela.",
    );

    await teclado.clear(temporaria());
    expect(temporaria()).toHaveAccessibleDescription("");
    await teclado.type(temporaria(), `${SENHA_TEMPORARIA_MOCK}{Enter}`);
    await abriu();
    expect(dados).not.toHaveLength(0);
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
    await abriu();
    expect(pedidos).not.toContain("DELETE /api/v1/sessao");
  });
});

describe("trocar a senha no menu da conta", () => {
  const conta = () => screen.getByRole("button", { name: `Conta de ${NOME_MOCK}` });
  const atual = () => screen.getByLabelText("Senha atual");
  const trocar = () => screen.getByRole("button", { name: "Trocar senha" });
  const aberto = () => screen.queryByRole("alertdialog", { name: "Trocar a senha" });
  async function abrir() {
    servidor.use(...handlers());
    renderizar(app);
    await teclado.click(await screen.findByRole("button", { name: `Conta de ${NOME_MOCK}` }));
    await teclado.click(screen.getByRole("menuitem", { name: "Trocar senha" }));
    await waitFor(() => expect(atual()).toHaveFocus());
  }

  it("com a atual e a nova, troca, e a pessoa continua no app", async () => {
    const corpos: unknown[] = [];
    servidor.events.on("request:start", async ({ request }) => {
      if (request.url.endsWith("/sessao/senha")) corpos.push(await request.clone().json());
    });
    await abrir();
    // A de agora pode ser curta: a regra vale para a nova.
    await teclado.type(atual(), SENHA_MOCK);
    await escrever(BOA);
    const ouvidos = ouvirAnuncios();
    await teclado.click(trocar());
    await waitFor(() => expect(aberto()).not.toBeInTheDocument());
    expect(corpos).toEqual([{ senha_atual: SENHA_MOCK, senha_nova: BOA }]);
    expect(conta()).toHaveFocus();
    await waitFor(() => expect(ouvidos).toContain("Senha trocada."));
    expect(irParaLogin).not.toHaveBeenCalled();
  });

  it("a atual errada é dita no campo dela, e a nova igual a ela também", async () => {
    await abrir();
    await teclado.type(atual(), "errada");
    await escrever(BOA);
    await teclado.click(trocar());
    await waitFor(() => expect(atual()).toHaveFocus());
    expect(atual()).toHaveAccessibleDescription("Não é a sua senha atual.");

    await teclado.clear(atual());
    await teclado.type(atual(), BOA);
    await teclado.click(trocar());
    expect(nova()).toHaveFocus();
    expect(nova()).toHaveAccessibleDescription("A senha nova não pode ser a de agora nem conter a de agora.");
  });

  it("“Voltar” e Esc desistem, e o foco volta ao menu da conta", async () => {
    const pedidos = anotarPedidos();
    await abrir();
    await teclado.type(atual(), SENHA_MOCK);
    await teclado.click(screen.getByRole("button", { name: "Voltar" }));
    await waitFor(() => expect(aberto()).not.toBeInTheDocument());
    expect(conta()).toHaveFocus();
    await teclado.click(conta());
    await teclado.click(screen.getByRole("menuitem", { name: "Trocar senha" }));
    expect(await screen.findByLabelText("Senha atual")).toHaveValue("");
    await teclado.keyboard("{Escape}");
    await waitFor(() => expect(aberto()).not.toBeInTheDocument());
    expect(pedidos).toEqual([]);
  });

  it("com o pedido no ar, Esc e “Voltar” esperam a resposta", async () => {
    await abrir();
    const soltar = segurar("post", "*/v1/sessao/senha");
    await teclado.type(atual(), SENHA_MOCK);
    await escrever(BOA);
    await teclado.click(trocar());
    await screen.findByRole("button", { name: "Salvando…" });
    await teclado.keyboard("{Escape}");
    await teclado.click(screen.getByRole("button", { name: "Voltar" }));
    expect(aberto()).toBeInTheDocument();
    soltar();
    await waitFor(() => expect(aberto()).not.toBeInTheDocument());
  });
});

function muitasTentativas() {
  const corpo = { error: { code: "muitas_tentativas", message: "Muitas tentativas." } };
  return HttpResponse.json(corpo, { status: 429, headers: { "Retry-After": "30" } });
}
