/**
 * O stream do `POST /v1/chat` de mock: os mesmos eventos, na mesma ordem e com o mesmo formato
 * que a API manda (ADR 0002, PR #82 e o que foi conferido em development em 22/12/2026).
 *
 * O `done` leva também o metadado interno que a API manda (consultas com Cypher, custo, versões
 * de prompt), de propósito: é assim que os testes garantem que o cliente não guarda nada disso.
 *
 * Roteiros de teste, escolhidos por uma marca no texto da pergunta (só existem no mock):
 * - `#llm_indisponivel` e `#tempo_esgotado`: o turno termina em `error` com esse código;
 * - `#resposta_nao_gravada`: a primeira tentativa termina em `error` no lugar do `done`, e o
 *   reenvio com o mesmo `turno_id` responde;
 * - `#queda`: na primeira tentativa a conexão fecha no meio, sem evento final;
 * - pergunta sobre cálculo de imposto: abstenção por estar fora de escopo.
 */
import type { Afirmacao, Citacao, MotivoAbstencao, PassoVerificacao, Tabela } from "../src/lib/api/tipos.ts";
import { ABSTENCAO_FORA_DE_ESCOPO, respostaDaDemo } from "./dados.ts";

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

/** O `AnswerResult` inteiro, como a API manda no `done`: a parte pública mais o metadado interno. */
export function resultadoCompleto(publico: ResultadoPublico): Record<string, unknown> {
  const consultas = publico.citations
    .filter((citacao) => citacao.label === "Consulta")
    .map((citacao) => ({
      ref: citacao.ref,
      rota: "ferramenta",
      ferramenta: citacao.props.ferramenta ?? null,
      cypher: "MATCH (t:TipoItem) OPTIONAL MATCH (i:ItemPatrimonial)-[:DO_TIPO]->(t) RETURN t, count(i)",
      params: {},
      filtros: {},
      derivacao: citacao.props.derivacao ?? null,
      linhas: citacao.props.linhas ?? 0,
      truncado: false,
      latency_ms: 41.5,
    }));
  return {
    ...publico,
    queries: consultas,
    confidence_components: publico.abstention_reason
      ? {}
      : { sustentacao: 1, fonte: publico.confidence, pergunta: 1 },
    route: publico.abstention_reason ? [] : ["ferramenta"],
    usage: {
      calls: 1,
      input_tokens: 812,
      cached_input_tokens: 0,
      output_tokens: 96,
      cost_usd: 0.00042,
      by_model: [
        { model: "modelo-de-mock", calls: 1, input_tokens: 812, output_tokens: 96, cost_usd: 0.00042 },
      ],
    },
    latency_ms: { roteador: 12.1, grafo: 41.5, verificacao: 8.3, total: 78.4 },
    prompt_versions: { roteador: "2", explicacao: "1" },
    versao_carga: "sintetica-2026-12",
    agent_version: "respostas-0.4",
    abstained: publico.abstention_reason !== null,
    cache: { hit: false, origin_request_id: null },
  };
}

const VERIFICACAO_APROVADA: PassoVerificacao[] = [
  { camada: 1, regra: "citacao_existe", ok: true, detalhe: null, refs: [] },
  { camada: 1, regra: "status_citavel", ok: true, detalhe: null, refs: [] },
  { camada: 1, regra: "valores_do_codigo", ok: true, detalhe: null, refs: ["Consulta:1"] },
  { camada: 1, regra: "cpf_em_claro", ok: true, detalhe: null, refs: [] },
  { camada: 2, regra: "explicacao", ok: true, detalhe: null, refs: [] },
];

function respostaComFontes(): ResultadoPublico {
  const demo = respostaDaDemo();
  return {
    answer: demo.conteudo,
    claims: demo.afirmacoes,
    citations: demo.citacoes,
    tables: demo.tabelas,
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

/** O título de regra: o começo da pergunta, cortado em palavra inteira. */
export function tituloProvisorio(pergunta: string, limite = 57): string {
  const texto = pergunta.split(/\s+/).filter(Boolean).join(" ");
  if (texto.length <= limite) return texto || "Nova conversa";
  const corte = texto.slice(0, limite);
  return `${corte.slice(0, corte.lastIndexOf(" ")) || corte}...`;
}

/** O título definitivo, que na API vem do modelo: aqui, as primeiras palavras sem a pontuação. */
export function tituloDefinitivo(pergunta: string): string {
  if (/tipos de ativo/i.test(pergunta)) return "Tipos de ativo por contribuinte";
  const palavras = pergunta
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
    { type: "done", result: resultadoCompleto(resultado) },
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

  const resultado = /imposto/i.test(pergunta) ? abstencao() : respostaComFontes();
  if (resultado.abstention_reason === null) {
    eventos.push(
      { type: "status", stage: "consultando_grafo", route: "ferramenta" },
      { type: "status", stage: "verificando", route: "ferramenta" },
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
  eventos.push({ type: "done", result: resultadoCompleto(resultado) });
  return { eventos, resultado, erro: null };
}

interface Transmissao {
  /** Pausa entre um evento e o seguinte. Zero nos testes de unidade. */
  intervaloMs: number;
  /** Chamado logo antes de cada evento sair: é onde o handler grava o que a API grava antes de emitir. */
  antesDeEmitir: (evento: EventoDeMock) => void;
  /** A conexão fechou antes de o evento final sair: o cliente saiu, ou o roteiro acabou sem ele. */
  aoInterromper: () => void;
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

  return new ReadableStream<Uint8Array>({
    async pull(controle) {
      if (proximo > 0 && opcoes.intervaloMs > 0) {
        await new Promise((resolver) => setTimeout(resolver, opcoes.intervaloMs));
      }
      if (encerrado) return;
      const evento = eventos[proximo];
      if (evento === undefined) {
        encerrar();
        controle.close();
        return;
      }
      proximo += 1;
      opcoes.antesDeEmitir(evento);
      finalEmitido = ehFinal(evento);
      controle.enqueue(codificador.encode(quadro(evento)));
    },
    cancel: encerrar,
  });
}
