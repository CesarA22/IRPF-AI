import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, readdirSync } from "node:fs";
import { createServer, request as encaminhar, type IncomingHttpHeaders } from "node:http";
import type { AddressInfo } from "node:net";
import path from "node:path";
import { buffer } from "node:stream/consumers";
import { expect, test } from "@playwright/test";
import { SENHA_MOCK, USUARIO_MOCK } from "../mocks/handlers.ts";
import type { Conversa, PaginaConversas } from "../src/lib/api/tipos.ts";

/**
 * O roteiro de development (development.ts), rodado como no terminal, contra o app do e2e. No meio há
 * uma rede que derruba ou troca as respostas. O que ele escreve é comparado por inteiro: no lugar de
 * verdade, os pedidos levam o endereço, a senha, o cookie e o token de CSRF, e nada disso pode sair.
 */
const ROTEIRO = path.join(import.meta.dirname, "development.ts");
const ETAPAS = [
  "conferir as variáveis",
  "entrar",
  "abrir o navegador",
  "abrir a tela inicial",
  "enviar a pergunta",
  "receber a resposta com tabela",
  "abrir a fonte 1 pelo marcador",
  "marcar a conversa na lista",
  "recarregar e ver a mesma resposta",
];
const APAGAR = "apagar o que o roteiro criou";
const ENCERRAR = "encerrar a sessão";
const UMA_CONVERSA = /^\/api\/v1\/conversas\/[0-9a-f]{32}$/;

const ok = (etapa: string) => `ok      ${etapa}`;
const falhou = (etapa: string) => `FALHOU  ${etapa}`;
/** As etapas até a que falhou, com o motivo dela quando há um que possa ser dito. */
const ateFalhar = (etapa: string, motivo = "") => [
  ...ETAPAS.slice(0, ETAPAS.indexOf(etapa)).map(ok),
  falhou(etapa + motivo),
];

interface Pedido {
  metodo: string;
  caminho: string;
  cabecalhos: IncomingHttpHeaders;
  corpo: string;
}
/** O que a rede faz com um pedido: um código responde no lugar da API; em "cai", a conexão fecha. */
type Corte = number | "cai";
/** Cortado, o pedido não chega à API, ou só chega depois de `chegaEm`. Sem destino, ele passa. */
type Destino = Corte | { corte: Corte; chegaEm: number } | undefined;

const pausa = (ms: number) => new Promise((resolver) => setTimeout(resolver, ms));

/** O app do e2e atrás de uma rede que obedece à regra. `vistos` guarda o que passou por ela. */
async function comRede(regra: (pedido: Pedido) => Destino | Promise<Destino>) {
  const app = Number(process.env.E2E_PORTA_WEB);
  const vistos: string[] = [];
  const rede = createServer(async (req, res) => {
    const corpo = await buffer(req);
    const pedido = { metodo: req.method!, caminho: req.url!, cabecalhos: req.headers, corpo: `${corpo}` };
    const destino = await regra(pedido);
    const anotar = (desfecho: unknown) => vistos.push(`${pedido.metodo} ${pedido.caminho} ${desfecho}`);
    const { corte, chegaEm = 0 } = typeof destino === "object" ? destino : { corte: destino };
    if (corte !== undefined) {
      anotar(corte);
      if (corte === "cai") req.socket.destroy();
      else {
        res.writeHead(corte, { "Content-Type": "application/json", Location: "/outro" });
        res.end(JSON.stringify({ error: { code: "x", message: `segredo de ${corpo}` } }));
      }
      if (chegaEm === 0) return;
      await pausa(chegaEm);
    }
    const { method, headers } = req;
    const ida = encaminhar({ port: app, path: req.url, method, headers }, (volta) => {
      if (corte !== undefined) return void volta.resume();
      anotar(volta.statusCode);
      res.writeHead(volta.statusCode!, volta.headers);
      volta.pipe(res);
      res.on("close", () => ida.destroy());
    });
    ida.on("error", () => res.destroy());
    ida.end(corpo);
  });
  await new Promise<void>((pronta) => rede.listen(0, "127.0.0.1", pronta));
  const { port } = rede.address() as AddressInfo;
  return {
    vistos,
    host: `localhost:${port}`,
    fechar: () => {
      rede.closeAllConnections();
      rede.close();
    },
  };
}

/** Roda o roteiro em uma pasta vazia, com o registro de depuração do Playwright pedido por fora. */
async function rodar(host: string, usuario: string, trocas: Record<string, string | undefined> = {}) {
  const pasta = test.info().outputPath(randomUUID());
  mkdirSync(pasta, { recursive: true });
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    RAILWAY_ENVIRONMENT_NAME: "development",
    RAILWAY_SERVICE_WEB_URL: host,
    APP_USER: usuario,
    APP_PASSWORD: SENHA_MOCK,
    E2E_JANELA_MS: "1500",
    DEBUG: "pw:*",
    // O executor dos testes passa as cores adiante, e o Node avisa do conflito entre as duas.
    FORCE_COLOR: undefined,
    NO_COLOR: undefined,
    ...trocas,
  };
  const processo = spawn(process.execPath, [ROTEIRO], { cwd: pasta, env });
  const [saida, erros, codigo] = await Promise.all([
    buffer(processo.stdout),
    buffer(processo.stderr),
    new Promise((terminou) => processo.on("close", terminou)),
  ]);
  return {
    codigo,
    linhas: `${saida}`.trimEnd().split("\n"),
    erros: `${erros}`,
    arquivos: readdirSync(pasta),
  };
}

const eOChat = ({ metodo, caminho }: Pedido) => metodo === "POST" && caminho === "/api/v1/chat";
const daConversa = (metodo: string) => (pedido: Pedido) =>
  pedido.metodo === metodo && UMA_CONVERSA.test(pedido.caminho);
const daSessao = (metodo: string) => (pedido: Pedido) =>
  pedido.metodo === metodo && pedido.caminho === "/api/v1/sessao";
const quando =
  (qual: (pedido: Pedido) => boolean, destino: Destino) =>
  (pedido: Pedido): Destino =>
    qual(pedido) ? destino : undefined;

test("confere o fluxo, apaga a conversa que criou e encerra a sessão", async () => {
  const rede = await comRede(() => undefined);
  const { codigo, linhas, erros, arquivos } = await rodar(rede.host, `${USUARIO_MOCK}+${randomUUID()}`);
  rede.fechar();
  expect(linhas).toEqual([...ETAPAS, APAGAR, ENCERRAR].map(ok));
  expect([codigo, erros, arquivos]).toEqual([0, "", []]);
  const limpeza = rede.vistos.filter((visto) => /^(DELETE|GET \/api\/v1\/conversas\/.* 404)/.test(visto));
  expect(limpeza.map((visto) => visto.replace(/[0-9a-f]{32}/, "<id>"))).toEqual([
    "DELETE /api/v1/conversas/<id> 200",
    "GET /api/v1/conversas/<id> 404",
    "DELETE /api/v1/sessao 204",
  ]);
});

test("sem as variáveis de development, para antes de qualquer pedido", async () => {
  const rede = await comRede(() => undefined);
  const recusas: [Record<string, string | undefined>, string][] = [
    [{ RAILWAY_ENVIRONMENT_NAME: "production" }, "elas não são de development"],
    [{ RAILWAY_SERVICE_WEB_URL: `${rede.host}/caminho` }, "RAILWAY_SERVICE_WEB_URL não é um domínio"],
  ];
  for (const nome of ["RAILWAY_ENVIRONMENT_NAME", "RAILWAY_SERVICE_WEB_URL", "APP_USER", "APP_PASSWORD"]) {
    for (const valor of [undefined, "", "  "]) recusas.push([{ [nome]: valor }, `falta ${nome}`]);
  }
  for (const [trocas, motivo] of recusas) {
    const { codigo, linhas, erros, arquivos } = await rodar(rede.host, USUARIO_MOCK, trocas);
    expect(linhas).toEqual([falhou(`conferir as variáveis: ${motivo}`)]);
    expect([codigo, erros, arquivos]).toEqual([1, "", []]);
  }
  rede.fechar();
  expect(rede.vistos).toEqual([]);
});

test("fora desta máquina, só com criptografia", async () => {
  const rede = await comRede(() => undefined);
  const { codigo, linhas, erros } = await rodar(rede.host.replace("localhost", "127.0.0.1"), USUARIO_MOCK);
  rede.fechar();
  expect(linhas).toEqual(ateFalhar("entrar"));
  // A rede dos testes não tem criptografia: o pedido não chega a ser um pedido.
  expect([codigo, erros, rede.vistos]).toEqual([1, "", []]);
});

test("sem o navegador instalado, ainda encerra a sessão", async () => {
  const rede = await comRede(() => undefined);
  const semNavegador = { PLAYWRIGHT_BROWSERS_PATH: test.info().outputPath("vazia") };
  const { linhas, erros } = await rodar(rede.host, USUARIO_MOCK, semNavegador);
  rede.fechar();
  expect(linhas).toEqual([...ateFalhar("abrir o navegador"), ok(ENCERRAR)]);
  expect(erros).toBe("");
});

for (const [nome, erro] of [
  ["um erro", "throw(Error('segredo'))"],
  ["uma promessa recusada", "Promise.reject(Error('segredo'))"],
]) {
  test(`${nome} que escapa das etapas não sai como veio, e a limpeza acontece`, async () => {
    const rede = await comRede(() => undefined);
    const { codigo, linhas, erros } = await rodar(rede.host, `${USUARIO_MOCK}+${randomUUID()}`, {
      NODE_OPTIONS: `--import=data:text/javascript,setTimeout(()=>{${erro}},1500)`,
    });
    rede.fechar();
    const aviso = falhou("erro fora das etapas");
    expect(linhas).toContain(aviso);
    expect(linhas.filter((linha) => linha !== aviso)).toEqual([...ETAPAS, APAGAR, ENCERRAR].map(ok));
    expect([codigo, erros]).toEqual([1, ""]);
  });
}

const RESPONDEU = ": a API respondeu ";
const NAO_RESPONDEU = ": a API não respondeu";
const INCERTA = ": o envio ficou sem confirmação, e a conversa ainda pode surgir";
for (const [nome, regra, esperado] of [
  ["login sem conexão", quando(daSessao("POST"), "cai"), ateFalhar("entrar")],
  ["login recusado", quando(daSessao("POST"), 401), ateFalhar("entrar", `${RESPONDEU}401`)],
  // Seguir o desvio mandaria a senha para o endereço que a resposta dissesse.
  ["login desviado", quando(daSessao("POST"), 307), ateFalhar("entrar", `${RESPONDEU}307`)],
  [
    "a tela não abre",
    quando(({ caminho }) => caminho === "/", "cai"),
    [...ateFalhar("abrir a tela inicial"), ok(ENCERRAR)],
  ],
  [
    "a pergunta não chega à API",
    quando(eOChat, "cai"),
    [...ateFalhar("enviar a pergunta", NAO_RESPONDEU), falhou(APAGAR + INCERTA), ok(ENCERRAR)],
  ],
  [
    "a API recusa a pergunta",
    quando(eOChat, 422),
    [...ateFalhar("enviar a pergunta", `${RESPONDEU}422`), ok(APAGAR), ok(ENCERRAR)],
  ],
  [
    "a página da conversa não volta",
    quando(({ caminho }) => /^\/conversas\/[0-9a-f]{32}$/.test(caminho), "cai"),
    [...ateFalhar("recarregar e ver a mesma resposta"), ok(APAGAR), ok(ENCERRAR)],
  ],
  [
    "a conversa não é apagada, sem conexão",
    quando(daConversa("DELETE"), "cai"),
    [...ETAPAS.map(ok), falhou(APAGAR), ok(ENCERRAR)],
  ],
  [
    "a conversa não é apagada, com a API fora do ar",
    quando(daConversa("DELETE"), 503),
    [...ETAPAS.map(ok), falhou(`${APAGAR}${RESPONDEU}503`), ok(ENCERRAR)],
  ],
  [
    "a conversa não é lida, sem conexão",
    quando(daConversa("GET"), "cai"),
    [...ETAPAS.map(ok), falhou(APAGAR + NAO_RESPONDEU), ok(ENCERRAR)],
  ],
  [
    "a conversa não é lida, com a API fora do ar",
    quando(daConversa("GET"), 503),
    [...ETAPAS.map(ok), falhou(`${APAGAR}${RESPONDEU}503`), ok(ENCERRAR)],
  ],
  [
    "a sessão não é encerrada",
    quando(daSessao("DELETE"), "cai"),
    [...[...ETAPAS, APAGAR].map(ok), falhou(ENCERRAR)],
  ],
  [
    "a pergunta e a limpeza falham",
    (pedido: Pedido) => (eOChat(pedido) ? 503 : daSessao("DELETE")(pedido) ? 500 : undefined),
    [
      ...ateFalhar("enviar a pergunta", `${RESPONDEU}503`),
      falhou(APAGAR + INCERTA),
      falhou(`${ENCERRAR}${RESPONDEU}500`),
    ],
  ],
] as const) {
  test(`${nome}: diz a etapa, e nada do pedido`, async () => {
    const rede = await comRede(regra);
    const { codigo, linhas, erros, arquivos } = await rodar(rede.host, `${USUARIO_MOCK}+${randomUUID()}`);
    rede.fechar();
    expect(linhas).toEqual(esperado);
    expect([codigo, erros, arquivos]).toEqual([1, "", []]);
  });
}

/** Quantas conversas a conta tem, vistas de uma sessão nova. */
async function contar(usuario: string): Promise<number> {
  const app = `http://localhost:${process.env.E2E_PORTA_WEB}/api/v1`;
  const login = await fetch(`${app}/sessao`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ usuario, senha: SENHA_MOCK }),
  });
  const headers = { Cookie: login.headers.getSetCookie()[0]!.split(";")[0]! };
  const lista = await fetch(`${app}/conversas?limite=100`, { headers });
  return ((await lista.json()) as PaginaConversas).itens.length;
}

for (const [nome, corte, chegaEm, motivo] of [
  ["a borda responde 502", 502, 1100, `${RESPONDEU}502`],
  ["a conexão cai", "cai", 4200, NAO_RESPONDEU],
] as const) {
  test(`${nome}, e a API cria a conversa ${chegaEm} ms depois: ela é apagada`, async () => {
    const usuario = `${USUARIO_MOCK}+${randomUUID()}`;
    const antes = await contar(usuario);
    let leituras = 0;
    const rede = await comRede((pedido) => {
      if (eOChat(pedido)) return { corte, chegaEm };
      // Uma leitura que falha no meio da espera não a encerra.
      return daConversa("GET")(pedido) && (leituras += 1) === 1 ? 503 : undefined;
    });
    const { codigo, linhas, erros } = await rodar(rede.host, usuario, { E2E_JANELA_MS: undefined });
    rede.fechar();
    expect(linhas).toEqual([...ateFalhar("enviar a pergunta", motivo), ok(APAGAR), ok(ENCERRAR)]);
    expect([codigo, erros]).toEqual([1, ""]);
    const apagadas = rede.vistos.filter((visto) => /^DELETE .*\/conversas\/[0-9a-f]{32} 200$/.test(visto));
    expect(apagadas).toHaveLength(1);
    expect(await contar(usuario)).toBe(antes);
  });
}

test("a API recusa o id, que já é de outra conversa: ela fica como está", async () => {
  const app = `http://localhost:${process.env.E2E_PORTA_WEB}`;
  let existente = "";
  let cabecalhos: Record<string, string> = {};
  const rede = await comRede(async (pedido) => {
    if (!eOChat(pedido)) return undefined;
    // Antes de o pedido chegar, outra pergunta cria a conversa com o mesmo id, em outro turno.
    cabecalhos = {
      "Content-Type": "application/json",
      Cookie: pedido.cabecalhos.cookie!,
      "X-CSRF-Token": String(pedido.cabecalhos["x-csrf-token"]),
    };
    const corpo = JSON.parse(pedido.corpo) as { conversation_id: string };
    existente = `${app}/api/v1/conversas/${corpo.conversation_id}`;
    const outra = JSON.stringify({ ...corpo, turno_id: "ab".repeat(16) });
    await (await fetch(`${app}/api/v1/chat`, { method: "POST", headers: cabecalhos, body: outra })).text();
    return undefined;
  });
  const { linhas, erros } = await rodar(rede.host, `${USUARIO_MOCK}+${randomUUID()}`);
  rede.fechar();
  expect(linhas).toEqual([...ateFalhar("enviar a pergunta", `${RESPONDEU}409`), ok(APAGAR), ok(ENCERRAR)]);
  expect(erros).toBe("");
  const { mensagens } = (await (await fetch(existente, { headers: cabecalhos })).json()) as Conversa;
  expect(mensagens).toHaveLength(2);
});
