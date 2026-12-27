import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { CSRF_MOCK, NOME_MOCK } from "../../../mocks/handlers.ts";
import { definirCsrf } from "@/lib/api/cliente";
import type { Conta } from "@/lib/api/tipos";
import { anotarPedidos, erro, segurar, tela, usuario } from "@/test/barra";
import { renderizar } from "@/test/render";
import { AGORA, servidor } from "@/test/servidor";
import { TelaUsuarios } from "./tela-usuarios";

const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/usuarios",
  useParams: () => ({}),
}));

const CRIAR = "POST /api/v1/admin/usuarios";
const FORMATO = "De 3 a 64 caracteres: letras sem acento, números, ponto, hífen e _.";

async function abrir() {
  definirCsrf(CSRF_MOCK);
  const { queryClient } = renderizar(tela({ conversa: <TelaUsuarios /> }));
  await linha(NOME_MOCK);
  return queryClient;
}
// A primeira carga da página, com a máquina ocupada, passa de um segundo.
const linha = (nome: string) => screen.findByRole("row", { name: new RegExp(nome) }, { timeout: 4000 });
/** Com o diálogo aberto, a tabela está fora da árvore de acessibilidade. */
const linhaAtrasDoDialogo = (nome: string) =>
  screen.findByRole("row", { name: new RegExp(nome), hidden: true }, { timeout: 4000 });
const novo = () => screen.getByRole("button", { name: "Novo usuário" });
const dialogo = () => screen.getByRole("alertdialog");
const nele = (nome: string) => within(dialogo()).getByRole("button", { name: nome });
const fechou = () => waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());

async function preencher(nome: string, login: string) {
  await usuario.click(novo());
  await usuario.type(screen.getByLabelText("Nome"), nome);
  await usuario.type(screen.getByLabelText("Usuário"), login);
}
/** Cria a conta e devolve a senha que apareceu. */
async function criar(nome: string, login: string): Promise<string> {
  await preencher(nome, login);
  await usuario.keyboard("{Enter}");
  const campo = await screen.findByLabelText<HTMLInputElement>("Senha temporária");
  const senha = campo.value;
  await usuario.click(nele("Concluir"));
  await fechou();
  return senha;
}
async function escolher(nome: string, acao: string) {
  await usuario.click(screen.getByRole("button", { name: `Opções de ${nome}` }));
  await usuario.click(await screen.findByRole("menuitem", { name: acao }));
  await screen.findByRole("alertdialog");
}

describe("a página Usuários", () => {
  it("lista as contas, e da própria só se muda o nome", async () => {
    await abrir();
    const minha = await linha(NOME_MOCK);
    expect(minha).toHaveTextContent("consultor");
    expect(minha).toHaveTextContent("Admin");
    await usuario.click(within(minha).getByRole("button"));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Editar nome"]);
  });

  it("para quem não administra, ela não existe, nada é pedido e o menu da conta não a mostra", async () => {
    const pedidos: string[] = [];
    servidor.events.on("request:start", ({ request }) => pedidos.push(new URL(request.url).pathname));
    const sessao = { id: "a", usuario: "ana", nome: "Ana", papel: "usuario", csrf_token: "x" };
    servidor.use(
      http.get("*/v1/sessao", () => HttpResponse.json({ ...sessao, troca_de_senha_obrigatoria: false })),
    );
    const soltar = segurar("get", "*/v1/sessao");
    const { container } = renderizar(tela({ conversa: <TelaUsuarios /> }));
    // Enquanto não se sabe quem é, nada conta que ela existe.
    await waitFor(() => expect(pedidos).toContain("/api/v1/sessao"));
    expect(screen.queryByRole("heading", { level: 1 })).not.toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent(/usuário/i);
    soltar();
    expect(await screen.findByRole("heading", { name: "Página não encontrada" })).toBeInTheDocument();
    await usuario.click(screen.getByRole("button", { name: "Conta de Ana" }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Trocar senha"]);
    expect(pedidos).not.toContain("/api/v1/admin/usuarios");
  });

  it("quem administra chega a ela pelo menu da conta", async () => {
    await abrir();
    await usuario.click(screen.getByRole("button", { name: `Conta de ${NOME_MOCK}` }));
    await usuario.click(screen.getByRole("menuitem", { name: "Usuários" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledExactlyOnceWith("/usuarios"));
  });

  it("se a sessão não vem, a falha também não conta o que há ali, e dá para tentar de novo", async () => {
    servidor.use(http.get("*/v1/sessao", () => erro(500), { once: true }));
    const { container } = renderizar(tela({ conversa: <TelaUsuarios /> }));
    await screen.findByRole("heading", { name: "Não foi possível abrir a página" });
    expect(container).not.toHaveTextContent(/usuário/i);
    await usuario.click(screen.getByRole("button", { name: "Tentar de novo" }));
    expect(await linha(NOME_MOCK)).toBeInTheDocument();
  });

  it("se a lista não vem, dá para tentar de novo", async () => {
    servidor.use(http.get("*/v1/admin/usuarios", () => erro(500), { once: true }));
    renderizar(tela({ conversa: <TelaUsuarios /> }));
    await screen.findByRole("heading", { name: "Não foi possível carregar os usuários" });
    await usuario.click(screen.getByRole("button", { name: "Tentar de novo" }));
    expect(await linha(NOME_MOCK)).toBeInTheDocument();
  });
});

describe("criar uma conta", () => {
  it("a senha temporária aparece uma vez, com o usuário e o prazo, e dá para copiar", async () => {
    const copiar = vi.spyOn(navigator.clipboard, "writeText");
    const corpos: unknown[] = [];
    servidor.events.on("request:start", async ({ request }) => {
      if (request.method === "POST") corpos.push(await request.clone().json());
    });
    await abrir();
    await preencher("  Ana Lima ", "Ana.Lima");
    await usuario.click(nele("Criar usuário"));
    const campo = await screen.findByLabelText<HTMLInputElement>("Senha temporária");
    expect(corpos).toEqual([{ usuario: "Ana.Lima", nome: "Ana Lima", papel: "usuario" }]);
    expect(campo).toHaveFocus();
    expect(campo).toHaveAttribute("readonly");
    expect(campo.value.length).toBeGreaterThanOrEqual(20);
    const ate = new Date(AGORA.getTime() + 72 * 3_600_000);
    expect(dialogo()).toHaveTextContent("Passe esta senha a Ana Lima, que entra com o usuário Ana.Lima");
    expect(dialogo()).toHaveTextContent(ate.toLocaleDateString("pt-BR"));
    await usuario.click(nele("Copiar senha"));
    expect(copiar).toHaveBeenCalledExactlyOnceWith(campo.value);
    expect(nele("Copiada")).toBeInTheDocument();

    // Só "Concluir" a tira da tela.
    await usuario.keyboard("{Escape}");
    const senha = campo.value;
    await usuario.click(nele("Concluir"));
    await fechou();
    expect(novo()).toHaveFocus();
    expect(document.body.innerHTML).not.toContain(senha);
    expect(await linha("Ana Lima")).toHaveTextContent("Senha temporária");
    expect(await linha("Ana Lima")).toHaveTextContent("Ainda não entrou");
  });

  it("a senha não fica no cache, nem enquanto está na tela", async () => {
    const queryClient = await abrir();
    await preencher("Ana Lima", "ana.lima");
    await usuario.keyboard("{Enter}");
    const { value: senha } = await screen.findByLabelText<HTMLInputElement>("Senha temporária");
    await linhaAtrasDoDialogo("Ana Lima");
    const guardado = JSON.stringify(
      [queryClient.getQueryCache().getAll(), queryClient.getMutationCache().getAll()].map((cache) =>
        cache.map(({ state }) => state),
      ),
    );
    expect(guardado).toContain("Ana Lima");
    expect(guardado).not.toContain(senha);
  });

  it("sem a permissão de copiar, a senha fica selecionada", async () => {
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("negado"));
    await abrir();
    await preencher("Ana Lima", "ana.lima");
    await usuario.keyboard("{Enter}");
    await screen.findByLabelText("Senha temporária");
    await usuario.click(nele("Copiar senha"));
    expect(await screen.findByText(/^Não foi possível copiar/)).toBeInTheDocument();
    expect(screen.getByLabelText("Senha temporária")).toHaveFocus();
  });

  it.each(["ab", "ana lima", "aná", "ana@lima"])("“%s” não é um usuário: nada é pedido", async (login) => {
    const pedidos = anotarPedidos();
    await abrir();
    await preencher("Ana Lima", login);
    await usuario.click(nele("Criar usuário"));
    const campo = screen.getByLabelText("Usuário");
    expect(campo).toHaveFocus();
    expect(campo).toHaveAttribute("aria-invalid", "true");
    expect(campo).toHaveAccessibleDescription(FORMATO);
    await usuario.type(campo, "x");
    expect(campo).not.toHaveAttribute("aria-invalid");
    expect(pedidos).toEqual([]);
  });

  it.each(["00000000000", "000.000.000-00"])("“%s” parece um CPF: nenhum campo o aceita", async (numero) => {
    const pedidos = anotarPedidos();
    await abrir();
    await preencher(`Ana ${numero}`, numero);
    await usuario.click(nele("Criar usuário"));
    const nome = screen.getByLabelText("Nome");
    expect(nome).toHaveFocus();
    expect(nome).toHaveAccessibleDescription("Tire o número de documento do nome.");
    await usuario.clear(nome);
    await usuario.type(nome, "Ana Lima{Enter}");
    expect(nome).not.toHaveAttribute("aria-invalid");
    const login = screen.getByLabelText("Usuário");
    expect(login).toHaveFocus();
    expect(login).toHaveAccessibleDescription("Não use um número de documento. Escolha outro, com letras.");
    expect(pedidos).toEqual([]);
  });

  it("se a API recusa o que a tela aceitou, a tela não culpa um campo só", async () => {
    await abrir();
    servidor.use(http.post("*/v1/admin/usuarios", () => erro(422, "validation_error"), { once: true }));
    await preencher("Ana Lima", "ana.lima");
    await usuario.click(nele("Criar usuário"));
    expect(
      await screen.findByText("O nome ou o usuário não pode ser usado. Confira os dois."),
    ).toHaveAttribute("role", "alert");
  });

  it("o usuário que já existe: o campo diz por quê, e outro serve", async () => {
    await abrir();
    await preencher("Ana Lima", "consultor");
    await usuario.click(nele("Criar usuário"));
    const campo = screen.getByLabelText("Usuário");
    await waitFor(() => expect(campo).toHaveFocus());
    expect(campo).toHaveAccessibleDescription("Já existe uma conta com este usuário.");
    await usuario.clear(campo);
    await usuario.type(campo, "ana.lima{Enter}");
    expect(await screen.findByLabelText("Senha temporária")).toBeInTheDocument();
  });

  it("sem resposta, a tela não diz que não criou, e a lista é relida", async () => {
    await abrir();
    servidor.use(http.post("*/v1/admin/usuarios", () => HttpResponse.error(), { once: true }));
    await preencher("Ana Lima", "ana.lima");
    await usuario.click(nele("Criar usuário"));
    expect(
      await screen.findByText(
        "Não foi possível confirmar. Se a pessoa aparecer na lista, redefina a senha dela.",
      ),
    ).toHaveAttribute("role", "alert");
    expect(nele("Criar usuário")).toHaveFocus();
  });

  it("dois envios são um pedido, e Esc espera a resposta", async () => {
    const pedidos = anotarPedidos();
    await abrir();
    const soltar = segurar("post", "*/v1/admin/usuarios");
    await preencher("Ana Lima", "ana.lima");
    await usuario.dblClick(nele("Criar usuário"));
    await usuario.keyboard("{Escape}");
    soltar();
    expect(await screen.findByLabelText("Senha temporária")).toBeInTheDocument();
    expect(pedidos).toEqual([CRIAR]);
  });

  it("“Voltar” e Esc desistem, e o foco volta ao botão", async () => {
    const pedidos = anotarPedidos();
    await abrir();
    await preencher("Ana Lima", "ana.lima");
    await usuario.click(nele("Voltar"));
    await fechou();
    expect(novo()).toHaveFocus();
    await usuario.click(novo());
    expect(screen.getByLabelText("Nome")).toHaveValue("");
    await usuario.keyboard("{Escape}");
    await fechou();
    expect(pedidos).toEqual([]);
  });
});

describe("mudar o nome", () => {
  const campo = () => screen.getByLabelText<HTMLInputElement>("Nome");
  const escrever = async (nome: string) => {
    await usuario.clear(campo());
    await usuario.type(campo(), nome);
  };

  it("o da própria conta: vai sem os espaços das pontas, e o canto já mostra o novo", async () => {
    const corpos: unknown[] = [];
    servidor.events.on("request:start", async ({ request }) => {
      if (request.method === "PATCH") corpos.push(await request.clone().json());
    });
    await abrir();
    await escolher(NOME_MOCK, "Editar nome");
    expect(campo()).toHaveFocus();
    expect(campo()).toHaveValue(NOME_MOCK);
    expect(campo().selectionEnd).toBe(NOME_MOCK.length);
    await usuario.keyboard("  Bruna Reis {Enter}");
    await fechou();
    expect(corpos).toEqual([{ nome: "Bruna Reis" }]);
    expect(await linha("Bruna Reis")).toHaveTextContent("Você");
    expect(await screen.findByRole("button", { name: "Conta de Bruna Reis" })).toBeInTheDocument();
    expect(screen.queryByText(NOME_MOCK)).not.toBeInTheDocument();
  });

  it("o de outra pessoa, também com a conta desativada", async () => {
    await abrir();
    await criar("Ana Lima", "ana.lima");
    await linha("Ana Lima");
    await escolher("Ana Lima", "Desativar");
    await usuario.click(nele("Desativar conta"));
    await fechou();
    await waitFor(async () => expect(await linha("Ana Lima")).toHaveTextContent("Desativada"));
    await escolher("Ana Lima", "Editar nome");
    await escrever("Ana Souza");
    await usuario.click(nele("Salvar nome"));
    await fechou();
    expect(await linha("Ana Souza")).toHaveTextContent("ana.lima");
    expect(screen.getByRole("button", { name: `Conta de ${NOME_MOCK}` })).toBeInTheDocument();
  });

  it.each([
    ["vazio", ""],
    ["só espaços", "   "],
    ["um número de documento", "000.000.000-00"],
    ["o mesmo de antes", ` ${NOME_MOCK} `],
  ])("%s: nada é pedido", async (_, nome) => {
    const pedidos = anotarPedidos();
    await abrir();
    await escolher(NOME_MOCK, "Editar nome");
    await usuario.clear(campo());
    if (nome) await usuario.type(campo(), nome);
    await usuario.click(nele("Salvar nome"));
    if (nome.includes(NOME_MOCK)) await fechou();
    else expect(dialogo()).toBeInTheDocument();
    expect(pedidos).toEqual([]);
  });

  it.each([
    [() => erro(422, "validation_error"), "Este nome não pode ser usado."],
    [() => HttpResponse.error(), "Não foi possível confirmar. Tente de novo."],
  ])("se não deu, o diálogo fica com o que foi escrito e diz por quê (%#)", async (resposta, texto) => {
    await abrir();
    servidor.use(http.patch("*/v1/admin/usuarios/:id", resposta, { once: true }));
    await escolher(NOME_MOCK, "Editar nome");
    await escrever("Bruna Reis");
    await usuario.click(nele("Salvar nome"));
    expect(await screen.findByText(texto)).toBeInTheDocument();
    expect(campo()).toHaveValue("Bruna Reis");
    await usuario.click(nele("Salvar nome"));
    await fechou();
    expect(await linha("Bruna Reis")).toBeInTheDocument();
  });
});

describe("mudar uma conta", () => {
  it("redefinir pergunta antes e mostra outra senha", async () => {
    await abrir();
    const primeira = await criar("Ana Lima", "ana.lima");
    await linha("Ana Lima");
    await escolher("Ana Lima", "Redefinir senha");
    expect(nele("Voltar")).toHaveFocus();
    await usuario.click(nele("Redefinir senha"));
    const campo = await screen.findByLabelText<HTMLInputElement>("Senha temporária");
    expect(campo.value).not.toBe(primeira);
    await usuario.click(nele("Concluir"));
    await fechou();
    expect(screen.getByRole("button", { name: "Opções de Ana Lima" })).toHaveFocus();
  });

  it("desativar pergunta antes; a desativada não tem senha a redefinir, só acesso a devolver", async () => {
    const pedidos = anotarPedidos();
    await abrir();
    await criar("Ana Lima", "ana.lima");
    await linha("Ana Lima");
    await escolher("Ana Lima", "Desativar");
    await usuario.click(nele("Voltar"));
    await fechou();
    expect(pedidos).toEqual([CRIAR]);

    await escolher("Ana Lima", "Desativar");
    await usuario.click(nele("Desativar conta"));
    await fechou();
    await waitFor(async () => expect(await linha("Ana Lima")).toHaveTextContent("Desativada"));
    expect(screen.getByRole("button", { name: "Opções de Ana Lima" })).toHaveFocus();

    await usuario.click(screen.getByRole("button", { name: "Opções de Ana Lima" }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Editar nome",
      "Reativar",
    ]);
    await usuario.keyboard("{Escape}");
    await escolher("Ana Lima", "Reativar");
    await usuario.click(nele("Reativar conta"));
    await fechou();
    await waitFor(async () => expect(await linha("Ana Lima")).not.toHaveTextContent("Desativada"));
  });

  it.each([
    [() => erro(409, "ultimo_admin"), "Esta é a única conta que administra, e não pode ser desativada."],
    [() => erro(502), "Não foi possível confirmar. Tente de novo."],
    [
      () => erro(404, "usuario_nao_encontrado"),
      "Não foi possível concluir agora. Tente de novo em instantes.",
    ],
  ])("se não deu, o diálogo fica e diz por quê (%#)", async (resposta, texto) => {
    await abrir();
    await criar("Ana Lima", "ana.lima");
    await linha("Ana Lima");
    servidor.use(http.patch("*/v1/admin/usuarios/:id", resposta, { once: true }));
    await escolher("Ana Lima", "Desativar");
    await usuario.click(nele("Desativar conta"));
    expect(await screen.findByText(texto)).toHaveAttribute("role", "alert");
    await usuario.click(nele("Desativar conta"));
    await fechou();
  });

  it("a conta desativada não tem situação de senha", async () => {
    const conta: Conta = {
      id: "b".repeat(32),
      usuario: "rui",
      nome: "Rui",
      papel: "usuario",
      ativa: false,
      troca_de_senha_obrigatoria: true,
      criada_em: AGORA.toISOString(),
      ultimo_acesso_em: AGORA.toISOString(),
      senha_alterada_em: null,
      senha_temporaria_expira_em: AGORA.toISOString(),
    };
    servidor.use(http.get("*/v1/admin/usuarios", () => HttpResponse.json([conta])));
    renderizar(tela({ conversa: <TelaUsuarios /> }));
    expect(await linha("Rui")).not.toHaveTextContent("Senha temporária");
    expect(await linha("Rui")).toHaveTextContent("Desativada");
  });
});
