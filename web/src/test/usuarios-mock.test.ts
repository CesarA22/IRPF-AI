import { getResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import { ID_COMPARTILHADA, ID_DEMO, TOKEN_COMPARTILHADO } from "../../mocks/dados.ts";
import {
  CSRF_MOCK,
  NOME_MOCK,
  SENHA_COMUM_MOCK,
  SENHA_MOCK,
  SENHA_TEMPORARIA_MOCK,
  USUARIO_MOCK,
} from "../../mocks/handlers.ts";
import type { Conta, Conversa, PaginaConversas, Sessao } from "@/lib/api/tipos";
import { novoTurnoId } from "@/lib/chat/turno-id";
import { handlers } from "@/test/servidor";
import politica from "./politica-de-senha.casos.json";

let api = handlers("cookie");
beforeEach(() => {
  api = handlers("cookie");
});

/** O pedido como chega à API, com o cookie da sessão ou sem nenhum. */
async function pedir(
  cookie: string | null,
  method: string,
  caminho: string,
  corpo?: object,
  csrf = CSRF_MOCK,
) {
  const headers = new Headers({ "X-CSRF-Token": csrf });
  if (cookie !== null) headers.set("Cookie", cookie);
  const body = corpo && JSON.stringify(corpo);
  const resposta = await getResponse(api, new Request(`http://api/v1${caminho}`, { method, headers, body }));
  return resposta!;
}

const cookieDe = (resposta: Response) => resposta.headers.getSetCookie()[0]!.split(";")[0]!;

async function entrar(usuario: string, senha = SENHA_MOCK): Promise<string> {
  const resposta = await pedir(null, "POST", "/sessao", { usuario, senha });
  expect(resposta.status).toBe(200);
  expect(await resposta.json()).toMatchObject({ usuario: usuario.toLowerCase() });
  return cookieDe(resposta);
}

/** O status e o código do erro, se houver. */
async function desfecho(resposta: Response) {
  const corpo = resposta.status === 204 ? {} : ((await resposta.json()) as { error?: { code: string } });
  return [resposta.status, corpo.error?.code];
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

  it("arquivar e desarquivar só valem para as conversas da própria conta", async () => {
    const [ana, bia] = [await entrar(`${USUARIO_MOCK}+ana`), await entrar(`${USUARIO_MOCK}+bia`)];
    const arquivadas = async (cookie: string) =>
      (
        (await (
          await pedir(cookie, "GET", "/conversas?arquivadas=true&limite=100")
        ).json()) as PaginaConversas
      ).itens.map((c) => c.id);
    const guardar = (cookie: string, id: string, arquivada: boolean) =>
      pedir(cookie, "PATCH", `/conversas/${id}`, { arquivada });
    const deExemplo = await arquivadas(bia);
    const nova = novoTurnoId();
    const corpo = { question: "Que documentos faltam?", conversation_id: nova, turno_id: novoTurnoId() };
    await (await pedir(ana, "POST", "/chat", { ...corpo, nova_conversa: true })).text();

    // A que só a Ana tem não existe para a Bia, como na API (404, e não 403), e fica onde estava.
    expect(await desfecho(await guardar(bia, nova, true))).toEqual([404, "conversa_nao_encontrada"]);
    expect(await ids(ana)).toContain(nova);
    expect(await arquivadas(ana)).toEqual(deExemplo);

    // A Ana arquiva a dela e a de exemplo. A de exemplo da Bia é outra, e continua na lista dela.
    for (const id of [nova, ID_DEMO]) expect((await guardar(ana, id, true)).status).toBe(200);
    expect(await arquivadas(ana)).toEqual(expect.arrayContaining([nova, ID_DEMO, ...deExemplo]));
    expect(await ids(ana)).not.toContain(ID_DEMO);
    expect(await ids(bia)).toContain(ID_DEMO);
    expect(await arquivadas(bia)).toEqual(deExemplo);

    // E a Bia não a devolve à lista da Ana.
    expect(await desfecho(await guardar(bia, nova, false))).toEqual([404, "conversa_nao_encontrada"]);
    expect(await arquivadas(ana)).toContain(nova);
    expect((await guardar(ana, nova, false)).status).toBe(200);
    expect(await ids(ana)).toContain(nova);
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

describe("a senha temporária do mock", () => {
  const NOVA = "um gato dorme na varanda";
  const USUARIO = `${USUARIO_MOCK}+nova-ana`;
  const trocar = (cookie: string, senha_nova: string, senha_atual = SENHA_TEMPORARIA_MOCK) =>
    pedir(cookie, "POST", "/sessao/senha", { senha_atual, senha_nova });

  it("a sessão dela só serve para se ler, trocar a senha e sair", async () => {
    const cookie = await entrar(USUARIO, SENHA_TEMPORARIA_MOCK);
    const lida = await (await pedir(cookie, "GET", "/sessao")).json();
    expect(lida).toMatchObject({ troca_de_senha_obrigatoria: true });
    const recusados = [
      ["GET", "/conversas"],
      ["GET", `/conversas/${ID_DEMO}`],
      ["PATCH", `/conversas/${ID_DEMO}`],
      ["DELETE", `/conversas/${ID_DEMO}`],
      ["POST", `/conversas/${ID_DEMO}/restaurar`],
      ["POST", `/conversas/${ID_DEMO}/compartilhar`],
      ["DELETE", `/conversas/${ID_DEMO}/compartilhar`],
      ["POST", "/chat"],
    ] as const;
    for (const [metodo, caminho] of recusados)
      expect([caminho, ...(await desfecho(await pedir(cookie, metodo, caminho)))]).toEqual([
        caminho,
        403,
        "troca_de_senha_obrigatoria",
      ]);
    expect(await desfecho(await pedir(cookie, "DELETE", "/sessao"))).toEqual([204, undefined]);
  });

  it("a troca encerra as sessões da conta e abre outra, e só a senha nova entra", async () => {
    const [uma, outra] = [
      await entrar(USUARIO, SENHA_TEMPORARIA_MOCK),
      await entrar(USUARIO, SENHA_TEMPORARIA_MOCK),
    ];
    const resposta = await trocar(uma, NOVA);
    expect(resposta.status).toBe(200);
    const cookie = cookieDe(resposta);
    const { csrf_token, ...sessao } = (await resposta.json()) as Sessao;
    expect(sessao).toMatchObject({ usuario: USUARIO, troca_de_senha_obrigatoria: false });
    for (const antiga of [uma, outra])
      expect(await desfecho(await pedir(antiga, "GET", "/sessao"))).toEqual([401, "sessao_necessaria"]);
    expect((await ids(cookie)).length).toBeGreaterThan(0);

    // O token de antes não vale na sessão nova.
    const renomear = (csrf: string) =>
      pedir(cookie, "PATCH", `/conversas/${ID_DEMO}`, { titulo: "Outro" }, csrf);
    expect(await desfecho(await renomear(CSRF_MOCK))).toEqual([403, "csrf_invalido"]);
    expect(await desfecho(await renomear(csrf_token))).toEqual([200, undefined]);

    const login = (senha: string) => pedir(null, "POST", "/sessao", { usuario: USUARIO, senha });
    expect(await desfecho(await login(SENHA_TEMPORARIA_MOCK))).toEqual([401, "credenciais_invalidas"]);
    expect(await desfecho(await login(NOVA))).toEqual([200, undefined]);
  });

  it("vencida, a certa diz que venceu e a errada não", async () => {
    const login = (senha: string) =>
      pedir(null, "POST", "/sessao", { usuario: `${USUARIO_MOCK}+vencida-ana`, senha });
    expect(await desfecho(await login(SENHA_TEMPORARIA_MOCK))).toEqual([401, "senha_temporaria_expirada"]);
    expect(await desfecho(await login("outra"))).toEqual([401, "credenciais_invalidas"]);
  });

  it("a troca recusa como a API: a de agora errada, a nova fora da política e o corpo malformado", async () => {
    const cookie = await entrar(USUARIO, SENHA_TEMPORARIA_MOCK);
    const recusas = [
      [NOVA, "errada", 403, "senha_atual_incorreta"],
      ["curta", SENHA_TEMPORARIA_MOCK, 422, "senha_curta"],
      [`${SENHA_TEMPORARIA_MOCK}!`, SENHA_TEMPORARIA_MOCK, 422, "senha_igual_temporaria"],
      [SENHA_COMUM_MOCK.toUpperCase(), SENHA_TEMPORARIA_MOCK, 422, "senha_comum"],
      ["", SENHA_TEMPORARIA_MOCK, 422, "validation_error"],
      ["a".repeat(1025), SENHA_TEMPORARIA_MOCK, 422, "validation_error"],
    ] as const;
    for (const [senha, atual, ...esperado] of recusas)
      expect(await desfecho(await trocar(cookie, senha, atual))).toEqual(esperado);
    const comAlgoAMais = { senha_atual: SENHA_TEMPORARIA_MOCK, senha_nova: NOVA, outra: 1 };
    expect((await pedir(cookie, "POST", "/sessao/senha", comAlgoAMais)).status).toBe(422);
    // A senha comum do mock também é da lista da API.
    const daApi = politica.casos.find(({ entrada }) => entrada === SENHA_COMUM_MOCK);
    expect(daApi?.codigo).toBe("senha_comum");
  });

  it("na troca que a própria pessoa pede, a de agora é a atual, e não a temporária", async () => {
    const cookie = await entrar(`${USUARIO_MOCK}+bia`);
    const primeira = await trocar(cookie, NOVA, SENHA_MOCK);
    expect(primeira.status).toBe(200);
    const { csrf_token } = (await primeira.json()) as Sessao;
    const corpo = { senha_atual: NOVA, senha_nova: `${NOVA}!` };
    const segunda = await pedir(cookieDe(primeira), "POST", "/sessao/senha", corpo, csrf_token);
    expect(await desfecho(segunda)).toEqual([422, "senha_igual_atual"]);
  });

  it("a senha errada na troca conta no mesmo limite do login", async () => {
    const cookie = await entrar(USUARIO, SENHA_TEMPORARIA_MOCK);
    for (let i = 0; i < 5; i += 1) await trocar(cookie, NOVA, `errada-${i}`);
    expect(await desfecho(await trocar(cookie, NOVA))).toEqual([429, "muitas_tentativas"]);
    const login = await pedir(null, "POST", "/sessao", { usuario: USUARIO_MOCK, senha: SENHA_MOCK });
    expect(await desfecho(login)).toEqual([429, "muitas_tentativas"]);
  });
});

describe("as contas do mock, para quem administra", () => {
  const ADMIN = `${USUARIO_MOCK}+chefe`;
  const nova = { usuario: "Ana.Lima", nome: " Ana Lima ", papel: "usuario" };
  type Criada = { conta: Conta; senha_temporaria: string; expira_em: string };
  const criar = async (cookie: string, corpo: object = nova) =>
    pedir(cookie, "POST", "/admin/usuarios", corpo);
  const doAdmin = async (cookie: string) =>
    (await (await pedir(cookie, "GET", "/admin/usuarios")).json()) as Conta[];

  it("a conta criada entra com a temporária, só vê as próprias conversas e não administra", async () => {
    const chefe = await entrar(ADMIN);
    const resposta = await criar(chefe);
    expect(resposta.status).toBe(201);
    const { conta, senha_temporaria, expira_em } = (await resposta.json()) as Criada;
    expect(conta).toMatchObject({
      usuario: "ana.lima",
      nome: "Ana Lima",
      papel: "usuario",
      ativa: true,
      troca_de_senha_obrigatoria: true,
      ultimo_acesso_em: null,
      senha_temporaria_expira_em: expira_em,
    });
    expect((await doAdmin(chefe)).map((c) => c.usuario)).toEqual(["ana.lima", ADMIN]);

    const temporaria = await entrar("ana.lima", senha_temporaria);
    const corpo = { senha_atual: senha_temporaria, senha_nova: "um gato dorme na varanda" };
    const { csrf_token } = (await (await pedir(temporaria, "GET", "/sessao")).json()) as Sessao;
    const ana = cookieDe(await pedir(temporaria, "POST", "/sessao/senha", corpo, csrf_token));
    expect(await ids(ana)).toEqual([]);
    expect(await desfecho(await pedir(ana, "GET", "/admin/usuarios"))).toEqual([403, "papel_insuficiente"]);
  });

  it("recusa como a API: login repetido ou malformado, conta que não existe e a própria", async () => {
    const chefe = await entrar(ADMIN);
    await criar(chefe);
    expect(await desfecho(await criar(chefe))).toEqual([409, "usuario_existente"]);
    for (const usuario of ["ab", "ana lima", "00000000000", "000.000.000-00"])
      expect(await desfecho(await criar(chefe, { ...nova, usuario }))).toEqual([422, "validation_error"]);
    for (const nome of [" ", "Ana 000.000.000-00"])
      expect((await criar(chefe, { ...nova, usuario: "outra", nome })).status).toBe(422);
    const minha = (await doAdmin(chefe)).find((c) => c.usuario === ADMIN)!;
    const mudar = (id: string, corpo: object) => pedir(chefe, "PATCH", `/admin/usuarios/${id}`, corpo);
    expect(await desfecho(await mudar(minha.id, { ativa: false }))).toEqual([409, "proprio_usuario"]);
    expect(await desfecho(await pedir(chefe, "POST", `/admin/usuarios/${minha.id}/senha`))).toEqual([
      409,
      "proprio_usuario",
    ]);
    expect(await desfecho(await mudar("a".repeat(32), { ativa: false }))).toEqual([
      404,
      "usuario_nao_encontrado",
    ]);
    expect((await mudar(minha.id, {})).status).toBe(422);
    // O nome, qualquer admin muda, inclusive o próprio, e a sessão aberta já o traz.
    expect((await mudar(minha.id, { nome: "  " })).status).toBe(422);
    expect(await (await mudar(minha.id, { nome: " Bruna Reis " })).json()).toMatchObject({
      nome: "Bruna Reis",
    });
    expect(await (await pedir(chefe, "GET", "/sessao")).json()).toMatchObject({ nome: "Bruna Reis" });
  });

  it("desativar e redefinir derrubam a sessão; a desativada não entra", async () => {
    const chefe = await entrar(ADMIN);
    const { conta, senha_temporaria } = (await (await criar(chefe)).json()) as Criada;
    const login = (senha: string) => pedir(null, "POST", "/sessao", { usuario: "ana.lima", senha });
    const ana = await entrar("ana.lima", senha_temporaria);
    const outra = (await (await pedir(chefe, "POST", `/admin/usuarios/${conta.id}/senha`)).json()) as Criada;
    expect(await desfecho(await pedir(ana, "GET", "/sessao"))).toEqual([401, "sessao_necessaria"]);
    expect(await desfecho(await login(senha_temporaria))).toEqual([401, "credenciais_invalidas"]);
    await pedir(chefe, "PATCH", `/admin/usuarios/${conta.id}`, { ativa: false });
    expect(await desfecho(await login(outra.senha_temporaria))).toEqual([401, "credenciais_invalidas"]);
    await pedir(chefe, "PATCH", `/admin/usuarios/${conta.id}`, { ativa: true });
    expect((await login(outra.senha_temporaria)).status).toBe(200);
  });
});
