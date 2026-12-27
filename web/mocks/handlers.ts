/**
 * Handlers MSW fiéis ao contrato das issues #59 e #60. Usados em dois lugares:
 * - nos testes do Vitest, com `setupServer` (msw/node);
 * - no servidor de mock (mocks/servidor.ts), que fica atrás do proxy do Next em dev e no e2e.
 *
 * Cada chamada de `criarHandlers` tem a própria memória: as conversas criadas e os turnos
 * respondidos pelo `POST /v1/chat` aparecem depois na lista e no `GET /v1/conversas/{id}`.
 */
import { createHash } from "node:crypto";
import { http, HttpResponse, type RequestHandler } from "msw";
import type {
  Compartilhado,
  Conta as ContaDaApi,
  Conversa,
  ConversaExcluida,
  ConversaResumo,
  EstadoTurno,
  Mensagem,
  MensagemAssistente,
  MensagemUsuario,
  Sessao,
} from "../src/lib/api/tipos.ts";
import { recusaDaSenha, reduzir } from "../src/lib/senha.ts";
import { reemissao, roteiro, tituloProvisorio, transmitir, type ResultadoPublico } from "./chat.ts";
import {
  comoNaApi,
  compartilhadoDeExemplo,
  compartilhadoHostil,
  conversaDeExemplo,
  conversasDeExemplo,
  retratoPublico,
  TOKEN_HOSTIL,
} from "./dados.ts";
import { criarPseudonimizador } from "./pseudonimo.ts";

/** "consultor+<qualquer coisa>" também entra, e cada um tem as suas conversas: o e2e usa um por teste. */
export const USUARIO_MOCK = "consultor";
const USUARIO = /^consultor(\+[\w-]+)?$/;
export const SENHA_MOCK = "irpf-demo";
/** A que quem administra teria dado a "consultor+nova-<nome>": só serve para criar outra. */
export const SENHA_TEMPORARIA_MOCK = "uma-temporaria-de-exemplo";
const COM_TEMPORARIA = /^consultor\+nova-/;
/** Aqui a temporária está certa, e o prazo dela já passou. */
const COM_TEMPORARIA_VENCIDA = /^consultor\+vencida-/;
/** A única que o mock tem na lista de senhas comuns. A da API é bem maior. */
export const SENHA_COMUM_MOCK = "correct horse battery staple";
/** O nome de exibição de todas as contas do mock. Não é de ninguém. */
export const NOME_MOCK = "Helena Prado";
export const CSRF_MOCK = "csrf-de-mock";
const COOKIE = "irpf_sessao";
/** O valor do cookie: isto, o nome do usuário e a versão da sessão, que muda quando a senha muda. */
const SESSAO_DE = "sessao-de-mock:";
const LIMITE_DE_FALHAS = 5;
/** O teto de `chat_max_question_chars` da API. */
const MAXIMO_DA_PERGUNTA = 2000;
/** O prazo da API para desfazer a exclusão (`DESFAZER_S`). */
const DESFAZER_MS = 30_000;
const HEX_32 = /^[0-9a-f]{32}$/;
/** Onze ou mais dígitos seguidos têm cara de documento: a API recusa o id, na dúvida. */
const PARECE_DOCUMENTO = /[0-9]{11}/;
const CAMPOS_DO_LOGIN = new Set(["usuario", "senha"]);
const MAXIMO_DO_LOGIN = 200;
const MAXIMO_DA_SENHA = 500;
const CAMPOS_DA_TROCA = new Set(["senha_atual", "senha_nova"]);
const MAXIMO_DA_TROCA = 1024;
const CAMPOS_DO_CHAT = new Set(["question", "conversation_id", "turno_id", "nova_conversa"]);
const CAMPOS_DA_CONTA_NOVA = new Set(["usuario", "nome", "papel"]);
const CAMPOS_DA_CONTA = new Set(["nome", "papel", "ativa"]);
const LOGIN = /^[A-Za-z0-9._-]{3,64}$/;
const MAXIMO_DO_NOME = 120;
/** Quanto vale a senha temporária. */
const TEMPORARIA_MS = 72 * 60 * 60_000;
const CAMPOS_DA_EDICAO = new Set(["titulo", "arquivada"]);
const MAXIMO_DO_TITULO = 120;
/** Os textos que a API (Pydantic, no modo padrão) aceita como booleano, além de 0 e 1. */
const TEXTOS_DE_VERDADEIRO = new Set(["1", "on", "t", "true", "y", "yes"]);
const TEXTOS_DE_FALSO = new Set(["0", "off", "f", "false", "n", "no"]);

/** O booleano do corpo, como a API o lê. `undefined`: o valor não serve (422). */
function booleano(valor: unknown, padrao: boolean): boolean | undefined {
  if (valor === undefined) return padrao;
  if (typeof valor === "boolean") return valor;
  if (valor === 0 || valor === 1) return valor === 1;
  if (typeof valor !== "string") return undefined;
  // Sem tirar espaços: para a API, " true " não é booleano.
  const texto = valor.toLowerCase();
  return TEXTOS_DE_VERDADEIRO.has(texto) ? true : TEXTOS_DE_FALSO.has(texto) ? false : undefined;
}

/** O token de cada versão da sessão. O da primeira é sempre o mesmo, para os testes. */
const csrfDe = ({ versao }: Conta) => (versao === 0 ? CSRF_MOCK : `${CSRF_MOCK}-${versao}`);

const idDaConta = (usuario: string) =>
  createHash("sha256").update(`conta:${usuario}`).digest("hex").slice(0, 32);

/** A sessão de quem entrou (`SessaoResponse`). Como na API, o id da conta sai do login. */
const sessaoDe = (usuario: string, conta: Conta): Sessao => ({
  id: idDaConta(usuario),
  usuario,
  nome: conta.nome,
  papel: conta.papel,
  troca_de_senha_obrigatoria: conta.senhaTemporaria,
  csrf_token: csrfDe(conta),
});

interface Opcoes {
  /** Instante de referência das datas. Fixo nas capturas, para os grupos não mudarem. */
  agora?: () => Date;
  /** `sempre`: dispensa o cookie (testes de componente). `cookie`: exige login, como a API. */
  sessao?: "sempre" | "cookie";
  /** De quem é a sessão que está `sempre` aberta. */
  usuario?: string;
  /** Pausa entre os eventos do chat. Zero nos testes; o servidor de mock usa uma pausa visível. */
  intervaloDoChatMs?: number;
}

/** O que um usuário criou ou mudou nesta instância. O resto das conversas dele sai de `dados.ts`. */
interface Conta {
  nome: string;
  papel: Sessao["papel"];
  ativa: boolean;
  criadaEm: string;
  ultimoAcessoEm: string | null;
  senhaAlteradaEm: string | null;
  /** Até quando vale a temporária. */
  expiraEm: string | null;
  /** A conta criada na página Usuários começa sem conversas. */
  semExemplos: boolean;
  /** Os logins que este admin criou. Só ele os vê: na API, todo admin vê todas as contas. */
  criadas: Set<string>;
  alteradas: Map<string, Conversa>;
  excluidas: Map<string, Excluida>;
  turnos: Map<string, Turno>;
  senha: string;
  /** Enquanto for, a sessão só serve para trocá-la ou sair. */
  senhaTemporaria: boolean;
  /** A sessão de outra versão não vale mais. */
  versao: number;
}

interface Excluida {
  /** Quando, em milissegundos. */
  em: number;
  /** Põe de volta no ar o link público que ela tinha. */
  devolverOLink: () => void;
}

/** O que a API guarda de um turno, pela chave conversa + `turno_id`. */
interface Turno {
  pergunta: string;
  estado: EstadoTurno;
  erroCodigo: string | null;
  tentativas: number;
  resultado: ResultadoPublico | null;
}

/** Id opaco como os da API: hex de 32, nunca com cara de documento. */
function idNovo(): string {
  for (;;) {
    const id = crypto.randomUUID().replaceAll("-", "");
    if (!PARECE_DOCUMENTO.test(id)) return id;
  }
}

/** Token como o da API (`secrets.token_urlsafe(32)`): 256 bits em base64 de URL, 43 caracteres. */
function tokenNovo(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  return btoa(String.fromCharCode(...bytes))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/, "");
}

function erro(status: number, code: string, message: string, headers?: HeadersInit) {
  return HttpResponse.json({ error: { code, message, request_id: "req-mock" } }, { status, headers });
}

const invalida = () => erro(422, "validation_error", "Requisição inválida.");

/** A API guarda o hash da forma normalizada: quem digita o acento de outro jeito entra igual. */
const mesmaSenha = (uma: string, outra: string) => uma.normalize("NFKC") === outra.normalize("NFKC");

/** Um texto que não é vazio nem passa do máximo, contado em caracteres, como na API. */
const cabeEm = (valor: unknown, maximo: number): valor is string =>
  typeof valor === "string" && valor !== "" && [...valor].length <= maximo;

const nomeDeConta = (valor: unknown): valor is string =>
  typeof valor === "string" && valor.trim() !== "" && [...valor.trim()].length <= MAXIMO_DO_NOME;

/** A conta como o admin a vê. */
const contaDaApi = (usuario: string, conta: Conta): ContaDaApi => ({
  id: idDaConta(usuario),
  usuario,
  nome: conta.nome,
  papel: conta.papel,
  ativa: conta.ativa,
  troca_de_senha_obrigatoria: conta.senhaTemporaria,
  criada_em: conta.criadaEm,
  ultimo_acesso_em: conta.ultimoAcessoEm,
  senha_alterada_em: conta.senhaAlteradaEm,
  senha_temporaria_expira_em: conta.expiraEm,
});

/** O corpo do pedido, ou null se não for um objeto JSON só com estes campos. */
async function lerCorpo(request: Request, campos: ReadonlySet<string>) {
  const corpo = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  if (corpo === null || typeof corpo !== "object" || Array.isArray(corpo)) return null;
  return Object.keys(corpo).every((campo) => campos.has(campo)) ? corpo : null;
}

/** A ordem em que a API lê a conversa: por turno, na ordem das perguntas, e cada resposta depois da sua. */
function porTurno(mensagens: Mensagem[]): Mensagem[] {
  // O menor id do turno é o da pergunta: a resposta nasce depois.
  const comeco = ({ turno_id }: Mensagem) =>
    Math.min(...mensagens.filter((m) => m.turno_id === turno_id).map((m) => m.id));
  return mensagens.toSorted((a, b) => comeco(a) - comeco(b) || a.id - b.id);
}

function resumoDe(conversa: Conversa): ConversaResumo {
  const resumo: Partial<Conversa> = { ...conversa };
  delete resumo.mensagens;
  delete resumo.compartilhamento;
  return resumo as ConversaResumo;
}

export function criarHandlers({
  agora = () => new Date(),
  sessao = "cookie",
  usuario: semLogin = USUARIO_MOCK,
  intervaloDoChatMs = 0,
}: Opcoes = {}): RequestHandler[] {
  let falhasDeLogin = 0;
  // Acima do id de qualquer mensagem de exemplo: a mensagem nova é sempre a de maior id.
  let proximoIdDeMensagem = 9_000_000_001;
  const contas = new Map<string, Conta>();
  /** Os retratos dos links criados nesta instância, pelo token, ou null se já foram revogados. */
  const retratos = new Map<string, Compartilhado | null>();
  const pseudonimizar = criarPseudonimizador();

  /** A conta deste login. Ela nasce quando alguém a usa pela primeira vez. */
  function contaDoLogin(usuario: string): Conta {
    const senhaTemporaria = COM_TEMPORARIA.test(usuario) || COM_TEMPORARIA_VENCIDA.test(usuario);
    const conta = contas.get(usuario) ?? {
      nome: NOME_MOCK,
      papel: "admin",
      ativa: true,
      criadaEm: agora().toISOString(),
      ultimoAcessoEm: null,
      senhaAlteradaEm: null,
      expiraEm: null,
      semExemplos: false,
      criadas: new Set<string>(),
      alteradas: new Map(),
      excluidas: new Map(),
      turnos: new Map(),
      senha: senhaTemporaria ? SENHA_TEMPORARIA_MOCK : SENHA_MOCK,
      senhaTemporaria,
      versao: 0,
    };
    contas.set(usuario, conta);
    return conta;
  }

  /** O login do mock, ou um que alguém criou na página Usuários. */
  const existe = (usuario: string) => USUARIO.test(usuario) || contas.has(usuario);

  /** O usuário da sessão, ou null sem sessão válida. */
  function usuarioDe(cookies: Record<string, string>): string | null {
    if (sessao === "sempre") return semLogin;
    const [usuario = "", versao] = (cookies[COOKIE] ?? "").split(SESSAO_DE)[1]?.split(":") ?? [];
    return existe(usuario) && versao === String(contaDoLogin(usuario).versao) ? usuario : null;
  }

  const contaDe = (cookies: Record<string, string>) => contaDoLogin(usuarioDe(cookies) ?? USUARIO_MOCK);

  /** Abre a sessão de agora da conta. O cookie não tem Max-Age: a validade é do servidor. */
  function abrirSessao(usuario: string) {
    const conta = contaDoLogin(usuario);
    conta.ultimoAcessoEm = agora().toISOString();
    const cookie = `${COOKIE}=${SESSAO_DE}${usuario}:${conta.versao}; HttpOnly; Secure; SameSite=Lax; Path=/`;
    return HttpResponse.json(sessaoDe(usuario, conta), { headers: { "Set-Cookie": cookie } });
  }

  /** O limite por IP conta juntas as falhas do login e as da senha de agora, na troca. */
  function falhaDeSenha(status: number, code: string, message: string) {
    falhasDeLogin += 1;
    return erro(status, code, message);
  }

  const muitasTentativas = () =>
    falhasDeLogin < LIMITE_DE_FALHAS
      ? null
      : erro(429, "muitas_tentativas", "Muitas tentativas. Aguarde antes de tentar de novo.", {
          "Retry-After": "30",
        });

  const conversaDe = ({ alteradas, excluidas, semExemplos }: Conta, id: string) =>
    excluidas.has(id) ? null : (alteradas.get(id) ?? (semExemplos ? null : conversaDeExemplo(id, agora())));

  /** O retrato do link, ou null: token fora do formato, desconhecido ou revogado. */
  function retratoDoLink(token: string): Compartilhado | null {
    // O retrato hostil não existe na API: é o que o e2e usa para provar a barreira de CPF do web.
    if (token === TOKEN_HOSTIL) return compartilhadoHostil(agora());
    const criado = retratos.get(token);
    // O link da conversa de exemplo vale enquanto não for revogado aqui.
    return criado === undefined ? compartilhadoDeExemplo(token, agora()) : criado;
  }

  /**
   * O turno que a conversa guarda. Os das conversas de exemplo só existem como mensagens: na
   * primeira vez, o registro sai delas, com a resposta gravada, para o reenvio e o 409 valerem
   * também para eles.
   */
  function turnoGuardado({ turnos }: Conta, conversa: Conversa, turnoId: string): Turno | undefined {
    const chave = `${conversa.id}:${turnoId}`;
    const registrado = turnos.get(chave);
    if (registrado) return registrado;
    const doTurno = conversa.mensagens.filter((m) => m.turno_id === turnoId);
    const pergunta = doTurno.find((m): m is MensagemUsuario => m.papel === "user");
    if (!pergunta) return undefined;
    const resposta = doTurno.find((m): m is MensagemAssistente => m.papel === "assistant");
    const turno: Turno = {
      pergunta: pergunta.conteudo,
      estado: pergunta.estado,
      erroCodigo: pergunta.erro_codigo,
      tentativas: 1,
      resultado: resposta
        ? {
            answer: resposta.conteudo,
            claims: resposta.afirmacoes,
            citations: resposta.citacoes,
            tables: resposta.tabelas,
            verification: resposta.verificacao,
            confidence: resposta.confianca,
            abstention_reason: resposta.abstencao,
          }
        : null,
    };
    turnos.set(chave, turno);
    return turno;
  }

  function resumos({ alteradas, excluidas, semExemplos }: Conta): ConversaResumo[] {
    const daqui = [...alteradas.values()].map(resumoDe);
    const dasSementes = (semExemplos ? [] : conversasDeExemplo(agora())).filter((c) => !alteradas.has(c.id));
    return [...daqui, ...dasSementes]
      .filter((c) => !excluidas.has(c.id))
      .sort((a, b) => b.atualizada_em.localeCompare(a.atualizada_em));
  }

  /** O turno inicial da conversa: o da pergunta de menor id, como na API. */
  function turnoInicial(conversa: Conversa): string | undefined {
    let primeira: Mensagem | undefined;
    for (const m of conversa.mensagens) {
      if (m.papel === "user" && (primeira === undefined || m.id < primeira.id)) primeira = m;
    }
    return primeira?.turno_id;
  }

  /**
   * Grava a pergunta (e a resposta, se houver) do turno, no lugar das que já existiam dele. Como
   * na API, cada mensagem mantém o id com que nasceu.
   */
  function gravarTurno(conversa: Conversa, turnoId: string, turno: Turno): void {
    const instante = agora().toISOString();
    const anteriores = conversa.mensagens.filter((m) => m.turno_id === turnoId);
    const base = { turno_id: turnoId, criada_em: instante, request_id: "req-mock" };
    const doTurno: Mensagem[] = [
      {
        ...base,
        id: anteriores.find((m) => m.papel === "user")?.id ?? proximoIdDeMensagem++,
        papel: "user",
        conteudo: turno.pergunta,
        estado: turno.estado,
        erro_codigo: turno.erroCodigo,
      },
    ];
    if (turno.resultado) {
      doTurno.push({
        ...base,
        id: anteriores.find((m) => m.papel === "assistant")?.id ?? proximoIdDeMensagem++,
        papel: "assistant",
        conteudo: turno.resultado.answer,
        afirmacoes: turno.resultado.claims,
        citacoes: turno.resultado.citations,
        tabelas: turno.resultado.tables,
        verificacao: turno.resultado.verification,
        confianca: turno.resultado.confidence,
        abstencao: turno.resultado.abstention_reason,
      });
    }
    conversa.mensagens = porTurno([
      ...conversa.mensagens.filter((m) => m.turno_id !== turnoId),
      ...doTurno.map(comoNaApi),
    ]);
  }

  const semSessao = (cookies: Record<string, string>) =>
    usuarioDe(cookies) === null ? erro(401, "sessao_necessaria", "Entre para continuar.") : null;

  /** Com a senha temporária, só se lê a sessão, se troca a senha e se sai. */
  const semAcesso = (cookies: Record<string, string>) =>
    semSessao(cookies) ??
    (contaDe(cookies).senhaTemporaria
      ? erro(403, "troca_de_senha_obrigatoria", "Troque a senha temporária para continuar.")
      : null);

  /** As contas são do admin. Quem muda algo também manda o token. */
  const semAdmin = (request: Request, cookies: Record<string, string>) =>
    semAcesso(cookies) ??
    (request.method === "GET" ? null : semCsrf(request, cookies)) ??
    (contaDe(cookies).papel === "admin"
      ? null
      : erro(403, "papel_insuficiente", "Só quem administra pode fazer isto."));

  /** Gera a temporária da conta e derruba as sessões dela. */
  function darTemporaria(conta: Conta) {
    const [senha, expiraEm] = [tokenNovo().slice(0, 24), new Date(agora().getTime() + TEMPORARIA_MS)];
    Object.assign(conta, {
      senha,
      senhaTemporaria: true,
      expiraEm: expiraEm.toISOString(),
      versao: conta.versao + 1,
    });
    return { senha_temporaria: senha, expira_em: expiraEm.toISOString() };
  }

  /** O login da conta deste id, entre as que este admin vê, ou null. */
  const loginDoId = (cookies: Record<string, string>, id: unknown) =>
    [usuarioDe(cookies)!, ...contaDe(cookies).criadas].find((login) => idDaConta(login) === id) ?? null;

  const semConta = () => erro(404, "usuario_nao_encontrado", "Conta não encontrada.");
  const proprioUsuario = () => erro(409, "proprio_usuario", "Isto não vale para a própria conta.");

  /** O id fora do formato é recusado antes de a API procurar a conversa. */
  const idInvalido = (id: unknown) => (HEX_32.test(String(id)) ? null : invalida());

  const semCsrf = (request: Request, cookies: Record<string, string>) =>
    request.headers.get("x-csrf-token") === csrfDe(contaDe(cookies))
      ? null
      : erro(403, "csrf_invalido", "Token de CSRF ausente ou inválido.");

  return [
    http.post("*/v1/sessao", async ({ request }) => {
      const corpo = await lerCorpo(request, CAMPOS_DO_LOGIN);
      const { usuario: digitado, senha } = corpo ?? {};
      if (!cabeEm(digitado, MAXIMO_DO_LOGIN) || !cabeEm(senha, MAXIMO_DA_SENHA)) return invalida();
      const demais = muitasTentativas();
      if (demais) return demais;
      // O login da conta é em minúsculas (ADR 0015): daqui em diante, só ele existe.
      const usuario = digitado.toLowerCase();
      const conta = existe(usuario) ? contaDoLogin(usuario) : null;
      if (!conta?.ativa || !mesmaSenha(senha, conta.senha))
        return falhaDeSenha(401, "credenciais_invalidas", "Usuário ou senha incorretos.");
      if (COM_TEMPORARIA_VENCIDA.test(usuario))
        return falhaDeSenha(401, "senha_temporaria_expirada", "A senha temporária venceu. Peça outra.");
      falhasDeLogin = 0;
      return abrirSessao(usuario);
    }),

    http.get("*/v1/sessao", ({ cookies }) => {
      return semSessao(cookies) ?? HttpResponse.json(sessaoDe(usuarioDe(cookies)!, contaDe(cookies)));
    }),

    // Derruba todas as sessões da conta, também esta, e abre outra.
    http.post("*/v1/sessao/senha", async ({ request, cookies }) => {
      const negado = semSessao(cookies) ?? semCsrf(request, cookies);
      if (negado) return negado;
      const { senha_atual: atual, senha_nova: nova } = (await lerCorpo(request, CAMPOS_DA_TROCA)) ?? {};
      if (!cabeEm(atual, MAXIMO_DA_TROCA) || !cabeEm(nova, MAXIMO_DA_TROCA)) return invalida();
      const demais = muitasTentativas();
      if (demais) return demais;
      const usuario = usuarioDe(cookies)!;
      const conta = contaDe(cookies);
      if (!mesmaSenha(atual, conta.senha))
        return falhaDeSenha(403, "senha_atual_incorreta", "A senha atual não confere.");
      const deAntes = conta.senhaTemporaria ? { temporaria: atual } : { atual };
      const comum = reduzir(nova) === reduzir(SENHA_COMUM_MOCK) ? "senha_comum" : null;
      const recusa = recusaDaSenha(nova, { usuario, nome: conta.nome, ...deAntes }) ?? comum;
      if (recusa) return erro(422, recusa, "A senha nova não pode ser esta.");
      Object.assign(conta, {
        senha: nova,
        senhaTemporaria: false,
        versao: conta.versao + 1,
        senhaAlteradaEm: agora().toISOString(),
        expiraEm: null,
      });
      falhasDeLogin = 0;
      return abrirSessao(usuario);
    }),

    http.delete("*/v1/sessao", ({ request, cookies }) => {
      return (
        semSessao(cookies) ??
        semCsrf(request, cookies) ??
        new HttpResponse(null, {
          status: 204,
          headers: { "Set-Cookie": `${COOKIE}=; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=0` },
        })
      );
    }),

    http.get("*/v1/admin/usuarios", ({ request, cookies }) => {
      const negado = semAdmin(request, cookies);
      if (negado) return negado;
      const logins = [usuarioDe(cookies)!, ...contaDe(cookies).criadas];
      const lista = logins.map((login) => contaDaApi(login, contaDoLogin(login)));
      return HttpResponse.json(lista.toSorted((a, b) => a.nome.localeCompare(b.nome, "pt-BR")));
    }),

    http.post("*/v1/admin/usuarios", async ({ request, cookies }) => {
      const negado = semAdmin(request, cookies);
      if (negado) return negado;
      const { usuario, nome, papel } = (await lerCorpo(request, CAMPOS_DA_CONTA_NOVA)) ?? {};
      if (typeof usuario !== "string" || !LOGIN.test(usuario) || PARECE_DOCUMENTO.test(usuario))
        return invalida();
      if (!nomeDeConta(nome) || !(papel === "admin" || papel === "usuario")) return invalida();
      const login = usuario.toLowerCase();
      if (existe(login)) return erro(409, "usuario_existente", "Já existe uma conta com este usuário.");
      const conta = contaDoLogin(login);
      Object.assign(conta, { nome: nome.trim(), papel, semExemplos: true });
      const temporaria = darTemporaria(conta);
      contaDe(cookies).criadas.add(login);
      return HttpResponse.json({ conta: contaDaApi(login, conta), ...temporaria }, { status: 201 });
    }),

    http.patch("*/v1/admin/usuarios/:id", async ({ params, request, cookies }) => {
      const negado = semAdmin(request, cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const corpo = await lerCorpo(request, CAMPOS_DA_CONTA);
      const { nome = null, papel = null, ativa = null } = corpo ?? {};
      if ((nome ?? papel ?? ativa) === null || (nome !== null && !nomeDeConta(nome))) return invalida();
      if (papel !== null && papel !== "admin" && papel !== "usuario") return invalida();
      if (ativa !== null && typeof ativa !== "boolean") return invalida();
      const login = loginDoId(cookies, params.id);
      if (login === null) return semConta();
      if (login === usuarioDe(cookies) && (papel === "usuario" || ativa === false)) return proprioUsuario();
      const conta = contaDoLogin(login);
      if (nomeDeConta(nome)) conta.nome = nome.trim();
      if (papel !== null) conta.papel = papel;
      if (ativa !== null) conta.ativa = ativa;
      if (papel !== null || ativa === false) conta.versao += 1;
      return HttpResponse.json(contaDaApi(login, conta));
    }),

    http.post("*/v1/admin/usuarios/:id/senha", ({ params, request, cookies }) => {
      const negado = semAdmin(request, cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const login = loginDoId(cookies, params.id);
      if (login === null) return semConta();
      return login === usuarioDe(cookies)
        ? proprioUsuario()
        : HttpResponse.json(darTemporaria(contaDoLogin(login)));
    }),

    http.get("*/v1/conversas", ({ request, cookies }) => {
      const negado = semAcesso(cookies);
      if (negado) return negado;
      const busca = new URL(request.url).searchParams;
      const arquivadas = busca.get("arquivadas") === "true";
      const q = (busca.get("q") ?? "").trim().toLowerCase();
      const limite = Number(busca.get("limite") ?? 20);
      if (!Number.isInteger(limite) || limite < 1 || limite > 100) {
        return erro(422, "validation_error", "Requisição inválida.");
      }
      const cursor = busca.get("cursor");
      if (cursor !== null && !/^\d+$/.test(cursor)) return erro(422, "cursor_invalido", "Cursor inválido.");
      const inicio = Number(cursor ?? 0);
      const todas = resumos(contaDe(cookies)).filter(
        (c) => c.arquivada === arquivadas && (!q || c.titulo.toLowerCase().includes(q)),
      );
      const fim = inicio + limite;
      return HttpResponse.json({
        itens: todas.slice(inicio, fim),
        proximo_cursor: fim < todas.length ? String(fim) : null,
      });
    }),

    http.get("*/v1/conversas/:id", ({ params, cookies }) => {
      const negado = semAcesso(cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const conversa = conversaDe(contaDe(cookies), String(params.id));
      return conversa
        ? HttpResponse.json(conversa)
        : erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
    }),

    // Renomear e/ou arquivar. `atualizada_em` não muda, e o link público segue com o nome de quando nasceu.
    http.patch("*/v1/conversas/:id", async ({ params, request, cookies }) => {
      const negado = semAcesso(cookies) ?? semCsrf(request, cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const corpo = await lerCorpo(request, CAMPOS_DA_EDICAO);
      if (corpo === null) return invalida();
      const titulo = corpo.titulo ?? null;
      const arquivada = (corpo.arquivada ?? null) === null ? null : booleano(corpo.arquivada, false);
      if (arquivada === undefined || (titulo === null && arquivada === null)) return invalida();
      if (titulo !== null) {
        if (typeof titulo !== "string" || !titulo.trim() || titulo.includes("\u0000")) return invalida();
        if ([...titulo].length > MAXIMO_DO_TITULO) return invalida();
      }
      const conta = contaDe(cookies);
      const conversa = conversaDe(conta, String(params.id));
      if (!conversa) return erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
      if (titulo !== null) {
        conversa.titulo = pseudonimizar(titulo).trim();
        conversa.titulo_origem = "manual";
      }
      if (arquivada !== null) conversa.arquivada = arquivada;
      conta.alteradas.set(conversa.id, conversa);
      return HttpResponse.json(resumoDe(conversa));
    }),

    // Excluir tira a conversa da lista e o link dela do ar, e guarda os dois para o desfazer. O id não
    // volta a servir para outra.
    http.delete("*/v1/conversas/:id", ({ params, request, cookies }) => {
      const negado = semAcesso(cookies) ?? semCsrf(request, cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const conta = contaDe(cookies);
      const conversa = conversaDe(conta, String(params.id));
      if (!conversa) return erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
      const token = conversa.compartilhamento?.token;
      const retrato = token === undefined ? null : retratoDoLink(token);
      if (token !== undefined) retratos.set(token, null);
      const excluidaEm = agora();
      conta.excluidas.set(conversa.id, {
        em: excluidaEm.getTime(),
        devolverOLink: () => void (token !== undefined && retratos.set(token, retrato)),
      });
      const corpo: ConversaExcluida = {
        excluida_em: excluidaEm.toISOString(),
        desfazer_ate: new Date(excluidaEm.getTime() + DESFAZER_MS).toISOString(),
      };
      return HttpResponse.json(corpo);
    }),

    // Desfazer a exclusão: só dentro do prazo, e só a de uma conversa que está excluída.
    http.post("*/v1/conversas/:id/restaurar", ({ params, request, cookies }) => {
      const negado = semAcesso(cookies) ?? semCsrf(request, cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const conta = contaDe(cookies);
      const id = String(params.id);
      const excluida = conta.excluidas.get(id);
      if (excluida === undefined || agora().getTime() - excluida.em > DESFAZER_MS) {
        return erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
      }
      conta.excluidas.delete(id);
      excluida.devolverOLink();
      return HttpResponse.json(resumoDe(conversaDe(conta, id)!));
    }),

    // A única rota /v1 sem sessão. Token fora do formato, desconhecido ou revogado: o mesmo 404.
    http.get("*/v1/compartilhados/:token", ({ params }) => {
      const retrato = retratoDoLink(String(params.token));
      if (retrato === null) return erro(404, "compartilhamento_nao_encontrado", "Link não encontrado.");
      return HttpResponse.json(retrato, {
        headers: { "Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow" },
      });
    }),

    // Um link ativo por conversa: repetir devolve o mesmo, com o retrato de quando foi criado.
    http.post("*/v1/conversas/:id/compartilhar", ({ params, request, cookies }) => {
      const negado = semAcesso(cookies) ?? semCsrf(request, cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const conta = contaDe(cookies);
      const conversa = conversaDe(conta, String(params.id));
      if (!conversa) return erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
      if (!conversa.compartilhamento) {
        const link = { token: tokenNovo(), criado_em: agora().toISOString() };
        retratos.set(link.token, retratoPublico(conversa, link.criado_em));
        conversa.compartilhada = true;
        conversa.compartilhamento = link;
        conta.alteradas.set(conversa.id, conversa);
      }
      return HttpResponse.json(conversa.compartilhamento);
    }),

    // Revogar apaga o link na hora. Sem link para apagar, responde 204 do mesmo jeito.
    http.delete("*/v1/conversas/:id/compartilhar", ({ params, request, cookies }) => {
      const negado = semAcesso(cookies) ?? semCsrf(request, cookies) ?? idInvalido(params.id);
      if (negado) return negado;
      const conta = contaDe(cookies);
      const conversa = conversaDe(conta, String(params.id));
      if (!conversa) return erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
      if (conversa.compartilhamento) {
        retratos.set(conversa.compartilhamento.token, null);
        conversa.compartilhada = false;
        conversa.compartilhamento = null;
        conta.alteradas.set(conversa.id, conversa);
      }
      return new HttpResponse(null, { status: 204 });
    }),

    http.post("*/v1/chat", async ({ request, cookies }) => {
      const negado = semAcesso(cookies) ?? semCsrf(request, cookies);
      if (negado) return negado;

      const corpo = await lerCorpo(request, CAMPOS_DO_CHAT);
      if (corpo === null) return invalida();
      const idValido = (valor: unknown): valor is string | null | undefined =>
        valor === undefined ||
        valor === null ||
        (typeof valor === "string" && HEX_32.test(valor) && !PARECE_DOCUMENTO.test(valor));
      if (
        typeof corpo.question !== "string" ||
        !idValido(corpo.conversation_id) ||
        !idValido(corpo.turno_id)
      ) {
        return invalida();
      }
      // Primeira pergunta com o id da conversa gerado pelo cliente (#141): exige os dois ids.
      const comIdDoCliente = booleano(corpo.nova_conversa, false);
      if (comIdDoCliente === undefined) return invalida();
      if (comIdDoCliente && (!corpo.conversation_id || !corpo.turno_id)) return invalida();
      const crua = corpo.question.trim();
      // O teto conta caracteres, como na API, e não unidades UTF-16.
      if (!crua || [...crua].length > MAXIMO_DA_PERGUNTA || crua.includes("\u0000")) return invalida();
      // Como a API: o CPF sai da pergunta antes de ela ser comparada, guardada ou virar título.
      const pergunta = pseudonimizar(crua);

      // A conversa e o turno são abertos antes do stream: 404 e 409 saem como HTTP comum.
      const semId = corpo.conversation_id === undefined || corpo.conversation_id === null;
      const conversaId = corpo.conversation_id ?? idNovo();
      const turnoId = corpo.turno_id ?? idNovo();
      const conta = contaDe(cookies);
      let conversa = semId ? null : conversaDe(conta, conversaId);
      // Só nasce conversa sem id (a API escolhe um) ou com `nova_conversa` (o id é o do cliente, e não
      // pode ser o de uma conversa excluída).
      if (conversa === null && !semId && (!comIdDoCliente || conta.excluidas.has(conversaId))) {
        return erro(404, "conversa_nao_encontrada", "Conversa não encontrada.");
      }
      // O id do cliente que já existe só vale como reenvio da primeira pergunta dela.
      if (comIdDoCliente && conversa !== null) {
        if (turnoInicial(conversa) !== turnoId) {
          return erro(409, "conversa_existente", "Esta conversa já existe: gere outro id para começar.");
        }
      }

      const chave = `${conversaId}:${turnoId}`;
      const existente = conversa ? turnoGuardado(conta, conversa, turnoId) : undefined;
      if (existente && existente.pergunta !== pergunta) {
        return erro(409, "turno_divergente", "Este turno_id já foi usado com outra pergunta.");
      }
      if (existente?.estado === "pendente") {
        return erro(409, "turno_em_andamento", "Este turno ainda está em andamento.");
      }

      const instante = agora().toISOString();
      if (conversa === null) {
        conversa = {
          id: conversaId,
          titulo: tituloProvisorio(pergunta),
          titulo_origem: "provisorio",
          arquivada: false,
          compartilhada: false,
          criada_em: instante,
          atualizada_em: instante,
          mensagens: [],
          compartilhamento: null,
        };
      }
      const aberta = conversa;
      conta.alteradas.set(conversaId, aberta);

      const headers = {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "X-Conversation-ID": conversaId,
        "X-Turno-ID": turnoId,
      };
      const semMudanca = { antesDeEmitir: () => true, aoInterromper: () => undefined };

      if (existente?.estado === "respondida" && existente.resultado) {
        // Reenvio de um turno já respondido: a resposta gravada sai de novo, sem rodar o agente.
        const eventos = reemissao(existente.resultado);
        return new HttpResponse(transmitir(eventos, { intervaloMs: intervaloDoChatMs, ...semMudanca }), {
          headers,
        });
      }

      const turno: Turno = existente ?? {
        pergunta,
        estado: "pendente",
        erroCodigo: null,
        tentativas: 0,
        resultado: null,
      };
      if (!existente) aberta.atualizada_em = instante; // turno novo: a conversa sobe na lista
      // Erro, interrompido ou novo: roda (de novo), no mesmo lugar.
      turno.estado = "pendente";
      turno.erroCodigo = null;
      turno.tentativas += 1;
      conta.turnos.set(chave, turno);
      const primeiroTurno = aberta.mensagens.every((m) => m.turno_id === turnoId);
      gravarTurno(aberta, turnoId, turno);

      const plano = roteiro(pergunta, { primeiroTurno, tentativa: turno.tentativas });
      /** O desfecho do roteiro vai para a conversa uma vez só; depois disso nada o desfaz. */
      function gravarDesfecho(): void {
        if (turno.estado !== "pendente") return;
        if (plano.resultado) {
          turno.estado = "respondida";
          turno.resultado = plano.resultado;
        } else if (plano.erro) {
          turno.estado = "erro";
          turno.erroCodigo = plano.erro;
        } else return; // roteiro sem final: a conexão fecha no meio
        gravarTurno(aberta, turnoId, turno);
      }
      const corpoDoStream = transmitir(plano.eventos, {
        intervaloMs: intervaloDoChatMs,
        sinal: request.signal,
        antesDeEmitir(evento) {
          // A API grava o desfecho ANTES de emitir o título definitivo e o evento final: o cliente
          // que sai em qualquer um dos dois encontra o turno já concluído.
          const tituloDefinitivo = evento.type === "title" && evento.provisional === false;
          if (tituloDefinitivo || evento.type === "done" || evento.type === "error") gravarDesfecho();
          if (evento.type !== "title") return true;
          // O nome que a pessoa deu nunca é trocado, e o título gerado nem sai.
          if (aberta.titulo_origem === "manual") return false;
          aberta.titulo = String(evento.title);
          aberta.titulo_origem = evento.provisional ? "provisorio" : "automatico";
          return true;
        },
        aoInterromper() {
          // O cliente saiu antes do desfecho. Depois dele, a saída não muda mais nada.
          if (turno.estado !== "pendente") return;
          turno.estado = "interrompida";
          gravarTurno(aberta, turnoId, turno);
        },
      });
      return new HttpResponse(corpoDoStream, { headers });
    }),
  ];
}
