import { getResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import { ID_COMPARTILHADA, ID_DEMO, TOKEN_COMPARTILHADO } from "../../mocks/dados.ts";
import { CSRF_MOCK, NOME_MOCK, SENHA_MOCK, USUARIO_MOCK } from "../../mocks/handlers.ts";
import type { Conversa, PaginaConversas } from "@/lib/api/tipos";
import { novoTurnoId } from "@/lib/chat/turno-id";
import { handlers } from "@/test/servidor";

let api = handlers("cookie");
beforeEach(() => {
  api = handlers("cookie");
});

/** O pedido como chega à API, com o cookie da sessão ou sem nenhum. */
async function pedir(cookie: string | null, method: string, caminho: string, corpo?: object) {
  const headers = new Headers({ "X-CSRF-Token": CSRF_MOCK });
  if (cookie !== null) headers.set("Cookie", cookie);
  const body = corpo && JSON.stringify(corpo);
  const resposta = await getResponse(api, new Request(`http://api/v1${caminho}`, { method, headers, body }));
  return resposta!;
}

async function entrar(usuario: string): Promise<string> {
  const resposta = await pedir(null, "POST", "/sessao", { usuario, senha: SENHA_MOCK });
  expect(resposta.status).toBe(200);
  expect(await resposta.json()).toMatchObject({ usuario: usuario.toLowerCase() });
  return resposta.headers.getSetCookie()[0]!.split(";")[0]!;
}

const ids = async (cookie: string) =>
  ((await (await pedir(cookie, "GET", "/conversas?limite=100")).json()) as PaginaConversas).itens.map(
    (c) => c.id,
  );

describe("cada usuário do mock tem as suas conversas", () => {
  it("a que um cria não aparece para o outro, nem abre", async () => {
    const [ana, bia] = [await entrar(`${USUARIO_MOCK}+ana`), await entrar(`${USUARIO_MOCK}+bia`)];
    const deExemplo = await ids(bia);
    const nova = novoTurnoId();
    const envio = await pedir(ana, "POST", "/chat", {
      question: "Quais tipos de ativo existem?",
      conversation_id: nova,
      turno_id: novoTurnoId(),
      nova_conversa: true,
    });
    expect(await envio.text()).toContain("event: done");

    expect(await ids(ana)).toEqual([nova, ...deExemplo]);
    expect(await ids(bia)).toEqual(deExemplo);
    expect((await pedir(ana, "GET", `/conversas/${nova}`)).status).toBe(200);
    expect((await pedir(bia, "GET", `/conversas/${nova}`)).status).toBe(404);
  });

  it("a conversa de exemplo é de cada um: o que um pergunta nela não aparece na do outro", async () => {
    const [ana, bia] = [await entrar(`${USUARIO_MOCK}+ana`), await entrar(`${USUARIO_MOCK}+bia`)];
    const mensagens = async (cookie: string) =>
      ((await (await pedir(cookie, "GET", `/conversas/${ID_DEMO}`)).json()) as Conversa).mensagens.length;
    const antes = await mensagens(bia);
    const corpo = { question: "E os do exterior?", conversation_id: ID_DEMO, turno_id: novoTurnoId() };
    await (await pedir(ana, "POST", "/chat", corpo)).text();

    expect(await mensagens(ana)).toBe(antes + 2);
    expect(await mensagens(bia)).toBe(antes);
  });

  it("sair e entrar de novo com o mesmo usuário encontra tudo no lugar", async () => {
    const nova = novoTurnoId();
    const corpo = {
      question: "Que documentos faltam?",
      conversation_id: nova,
      turno_id: novoTurnoId(),
      nova_conversa: true,
    };
    await (await pedir(await entrar(`${USUARIO_MOCK}+ana`), "POST", "/chat", corpo)).text();
    expect(await ids(await entrar(`${USUARIO_MOCK}+ana`))).toContain(nova);
  });

  it("escrito com maiúsculas, o usuário é a mesma conta, e a API o devolve em minúsculas", async () => {
    const digitado = `${USUARIO_MOCK}+TurmaA`;
    const daConta = {
      // O que `id_da_conta`, da API, dá para este usuário.
      id: "bfadb2ee0bcb3666184d65e05e562bec",
      usuario: `${USUARIO_MOCK}+turmaa`,
      nome: NOME_MOCK,
    };
    const resposta = await pedir(null, "POST", "/sessao", { usuario: digitado, senha: SENHA_MOCK });
    expect(await resposta.json()).toMatchObject(daConta);

    const cookie = await entrar(digitado);
    expect(await (await pedir(cookie, "GET", "/sessao")).json()).toMatchObject(daConta);
    await pedir(cookie, "DELETE", `/conversas/${ID_DEMO}`);
    expect(await ids(await entrar(daConta.usuario))).not.toContain(ID_DEMO);
  });

  it("o link público abre sem sessão, seja de quem for, e a revogação vale para todos", async () => {
    const ana = await entrar(`${USUARIO_MOCK}+ana`);
    const criado = await pedir(ana, "POST", `/conversas/${ID_DEMO}/compartilhar`);
    const { token } = (await criado.json()) as { token: string };
    const abre = async (link: string) => (await pedir(null, "GET", `/compartilhados/${link}`)).status;
    expect([await abre(token), await abre(TOKEN_COMPARTILHADO)]).toEqual([200, 200]);

    await pedir(ana, "DELETE", `/conversas/${ID_DEMO}/compartilhar`);
    await pedir(ana, "DELETE", `/conversas/${ID_COMPARTILHADA}/compartilhar`);
    expect([await abre(token), await abre(TOKEN_COMPARTILHADO)]).toEqual([404, 404]);
  });

  it("outro nome não entra, e cookie que não é do mock não vale", async () => {
    for (const usuario of ["outra pessoa", `${USUARIO_MOCK}+`, `x${USUARIO_MOCK}`]) {
      const resposta = await pedir(null, "POST", "/sessao", { usuario, senha: SENHA_MOCK });
      expect(resposta.status).toBe(401);
    }
    expect((await pedir("irpf_sessao=vencida", "GET", "/conversas")).status).toBe(401);
    expect((await pedir(null, "GET", "/conversas")).status).toBe(401);
  });
});
