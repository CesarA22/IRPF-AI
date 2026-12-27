/**
 * O stream do `POST /v1/chat` de mock: os mesmos eventos, na mesma ordem e com o mesmo formato
 * que a API manda (ADR 0002, PR #82 e o que foi conferido em development em 22/12/2026).
 *
 * O `done` sai no perfil público, como na API desde o #137: sem as consultas com Cypher, sem
 * custo, sem versões de prompt. O que o cliente faz com um `done` que traga mais do que isso é
 * testado direto na leitura do evento (`src/lib/chat/eventos.test.ts`).
 *
 * Roteiros de teste, escolhidos por uma marca no texto da pergunta (só existem no mock):
 * - `#llm_indisponivel` e `#tempo_esgotado`: o turno termina em `error` com esse código;
 * - `#resposta_nao_gravada`: a primeira tentativa termina em `error` no lugar do `done`, e o
 *   reenvio com o mesmo `turno_id` responde;
 * - `#queda`: na primeira tentativa a conexão fecha no meio, sem evento final;
 * - pergunta sobre cálculo de imposto: abstenção por estar fora de escopo;
 * - pergunta sobre carnê-leão: a orientação da Receita, citada por inteiro.
 */
import type { Afirmacao, Citacao, MotivoAbstencao, PassoVerificacao, Tabela } from "../src/lib/api/tipos.ts";
import {
  ABSTENCAO_FORA_DE_ESCOPO,
  respostaDaDemo,
  respostaDaOrientacao,
  type RespostaDeExemplo,
} from "./dados.ts";

export type EventoDeMock = { type: string } & Record<string, unknown>;

/** A parte do `AnswerResult` que vira mensagem da conversa. */
export interface ResultadoPublico {
  answer: string;
  claims: Afirmacao[];
  citations: Citacao[];
  tables: Tabela[];
  verification: PassoVerificacao[];
  confidence: number;
  abstention_reason: MotivoAbstencao | null;
}

export interface Roteiro {
  eventos: EventoDeMock[];
  /** Preenchido quando o roteiro termina em `done`: é o que a conversa guarda. */
  resultado: ResultadoPublico | null;
  /** Código do `error` final, quando o roteiro termina em erro. */
  erro: string | null;
}

const ehFinal = (evento: EventoDeMock) => evento.type === "done" || evento.type === "error";

/** Um evento no formato do stream: `event:` com o nome do `type` e o JSON em uma linha só. */
export function quadro(evento: EventoDeMock): string {
  return `event: ${evento.type}\ndata: ${JSON.stringify(evento)}\n\n`;
}

const MENSAGENS_DE_ERRO: Record<string, string> = {
  llm_indisponivel: "O serviço de IA está indisponível no momento. Tente novamente mais tarde.",
  tempo_esgotado: "A resposta passou do tempo limite.",
  resposta_nao_gravada: "A resposta não foi salva. Tente de novo.",
};

export function eventoDeErro(codigo: string): EventoDeMock {
  return { type: "error", code: codigo, message: MENSAGENS_DE_ERRO[codigo] ?? "Erro interno." };
}

/**
 * O `result` do `done`, no perfil público da API (#137): a lista permitida de
 * `api/perfil_publico.py`, e nada além dela.
 */
export function resultadoNoDone(publico: ResultadoPublico): Record<string, unknown> {
  return {
    answer: publico.answer,
    claims: publico.claims,
    citations: publico.citations,
    tables: publico.tables,
    verification: publico.verification,
    confidence: publico.confidence,
    abstained: publico.abstention_reason !== null,
    abstention_reason: publico.abstention_reason,
  };
}

const VERIFICACAO_APROVADA: PassoVerificacao[] = [
  { camada: 1, regra: "citacao_existe", ok: true, detalhe: null, refs: [] },
  { camada: 1, regra: "status_citavel", ok: true, detalhe: null, refs: [] },
  { camada: 1, regra: "valores_do_codigo", ok: true, detalhe: null, refs: ["Consulta:1"] },
  { camada: 1, regra: "cpf_em_claro", ok: true, detalhe: null, refs: [] },
  { camada: 2, regra: "explicacao", ok: true, detalhe: null, refs: [] },
];

function respostaComFontes({ conteudo, afirmacoes, citacoes, tabelas }: RespostaDeExemplo): ResultadoPublico {
  return {
    answer: conteudo,
    claims: afirmacoes,
    citations: citacoes,
    tables: tabelas,
    verification: VERIFICACAO_APROVADA,
    confidence: 0.9,
    abstention_reason: null,
  };
}

function abstencao(): ResultadoPublico {
  return {
    answer: ABSTENCAO_FORA_DE_ESCOPO,
    claims: [],
    citations: [],
    tables: [],
    verification: [],
    confidence: 0,
    abstention_reason: "fora_de_escopo",
  };
}

/** O texto em poucos pedaços, como os `token` do stream. Juntos, dão o texto inteiro. */
function emPedacos(texto: string, quantos = 5): string[] {
  const tamanho = Math.max(1, Math.ceil(texto.length / quantos));
  const pedacos: string[] = [];
  for (let i = 0; i < texto.length; i += tamanho) pedacos.push(texto.slice(i, i + tamanho));
  return pedacos;
}

/** Como na API, o pseudônimo de CPF sai da pergunta antes de tudo: nem um pedaço dele vira título. */
const semPseudonimo = (pergunta: string) => pergunta.replace(/<cpf:[^>]*>/g, " ");

/**
 * O título de regra. O da API só tem os termos de assunto da pergunta; aqui, sem o léxico dela, é o
 * começo da pergunta, cortado em palavra inteira.
 */
export function tituloProvisorio(pergunta: string, limite = 57): string {
  const texto = semPseudonimo(pergunta).split(/\s+/).filter(Boolean).join(" ");
  if (texto.length <= limite) return texto || "Nova conversa";
  const corte = texto.slice(0, limite);
  return `${corte.slice(0, corte.lastIndexOf(" ")) || corte}...`;
}

/** O título definitivo, que na API vem do modelo: aqui, as primeiras palavras sem a pontuação. */
export function tituloDefinitivo(pergunta: string): string {
  if (/tipos de ativo/i.test(pergunta)) return "Tipos de ativo por contribuinte";
  const palavras = semPseudonimo(pergunta)
    .replace(/[?!.#]/g, " ")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 6);
  return palavras.join(" ") || "Nova conversa";
}

/** Os eventos da reemissão de um turno já respondido: sem `status` e com o texto em um `token` só. */
export function reemissao(resultado: ResultadoPublico): EventoDeMock[] {
  return [
    { type: "citations", citations: resultado.citations },
    {
      type: "verification",
      steps: resultado.verification,
      confidence: resultado.confidence,
      confidence_components: {},
    },
    ...(resultado.answer ? [{ type: "token", text: resultado.answer }] : []),
    { type: "done", result: resultadoNoDone(resultado) },
  ];
}

interface Contexto {
  /** Primeiro turno da conversa: é quando o título sai. */
  primeiroTurno: boolean;
  /** 1 na primeira vez que este `turno_id` roda; cresce a cada reenvio que roda de novo. */
  tentativa: number;
}

export function roteiro(pergunta: string, { primeiroTurno, tentativa }: Contexto): Roteiro {
  const eventos: EventoDeMock[] = [];
  if (primeiroTurno) {
    eventos.push({ type: "title", title: tituloProvisorio(pergunta), provisional: true, source: "regra" });
  }
  eventos.push({ type: "status", stage: "roteando", route: null });

  const erro = /#(llm_indisponivel|tempo_esgotado)\b/.exec(pergunta)?.[1] ?? null;
  if (erro) {
    eventos.push({ type: "status", stage: "gerando", route: "vetorial" }, eventoDeErro(erro));
    return { eventos, resultado: null, erro };
  }

  const daReceita = /carnê-leão/i.test(pergunta);
  const resultado = /imposto/i.test(pergunta)
    ? abstencao()
    : respostaComFontes(daReceita ? respostaDaOrientacao() : respostaDaDemo());
  if (resultado.abstention_reason === null) {
    const route = daReceita ? "vetorial" : "ferramenta";
    eventos.push(
      { type: "status", stage: "consultando_grafo", route },
      { type: "status", stage: "verificando", route },
    );
  }
  if (pergunta.includes("#queda") && tentativa === 1) {
    // Sem evento final: a conexão fecha aqui.
    return { eventos, resultado: null, erro: null };
  }
  eventos.push(
    { type: "citations", citations: resultado.citations },
    {
      type: "verification",
      steps: resultado.verification,
      confidence: resultado.confidence,
      confidence_components: {},
    },
    ...emPedacos(resultado.answer).map((text) => ({ type: "token", text })),
  );
  if (pergunta.includes("#resposta_nao_gravada") && tentativa === 1) {
    eventos.push(eventoDeErro("resposta_nao_gravada"));
    return { eventos, resultado: null, erro: "resposta_nao_gravada" };
  }
  if (primeiroTurno) {
    eventos.push({ type: "title", title: tituloDefinitivo(pergunta), provisional: false, source: "llm" });
  }
  eventos.push({ type: "done", result: resultadoNoDone(resultado) });
  return { eventos, resultado, erro: null };
}

interface Transmissao {
  /** Pausa entre um evento e o seguinte. Zero nos testes de unidade. */
  intervaloMs: number;
  /**
   * Chamado logo antes de cada evento sair: é onde o handler grava o que a API grava antes de emitir.
   * Devolve se ele sai mesmo.
   */
  antesDeEmitir: (evento: EventoDeMock) => boolean;
  /** A conexão fechou antes de o evento final sair: o cliente saiu, ou o roteiro acabou sem ele. */
  aoInterromper: () => void;
  /**
   * O sinal do pedido. Por HTTP, quem avisa que o cliente saiu é o fechamento da conexão, que
   * cancela o stream. Dentro do processo (nos testes) o pedido pode ser cancelado antes de a
   * resposta chegar a ele: aí ninguém lê nem cancela o stream, e só o sinal conta que ele saiu.
   */
  sinal?: AbortSignal;
}

/** O corpo `text/event-stream`: um evento por leitura, na ordem. */
export function transmitir(eventos: EventoDeMock[], opcoes: Transmissao): ReadableStream<Uint8Array> {
  const codificador = new TextEncoder();
  let proximo = 0;
  let encerrado = false;
  let finalEmitido = false;

  function encerrar() {
    if (encerrado) return;
    encerrado = true;
    if (!finalEmitido) opcoes.aoInterromper();
  }

  if (opcoes.sinal?.aborted) encerrar();
  else opcoes.sinal?.addEventListener("abort", encerrar, { once: true });

  return new ReadableStream<Uint8Array>({
    async pull(controle) {
      if (proximo > 0 && opcoes.intervaloMs > 0) {
        await new Promise((resolver) => setTimeout(resolver, opcoes.intervaloMs));
      }
      if (encerrado) return;
      let evento = eventos[proximo++];
      while (evento !== undefined && !opcoes.antesDeEmitir(evento)) evento = eventos[proximo++];
      if (evento === undefined) {
        encerrar();
        controle.close();
        return;
      }
      finalEmitido = ehFinal(evento);
      controle.enqueue(codificador.encode(quadro(evento)));
    },
    cancel: encerrar,
  });
}
