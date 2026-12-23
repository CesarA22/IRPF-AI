import { describe, expect, it } from "vitest";
import { reemissao, roteiro } from "../../../mocks/chat.ts";
import { EventoInvalido, lerEvento } from "./eventos";

const bloco = (dados: unknown, evento = "message") => ({ evento, dados: JSON.stringify(dados) });

describe("lerEvento", () => {
  it("lê cada evento do contrato pelo `type` do JSON", () => {
    expect(lerEvento(bloco({ type: "status", stage: "roteando", route: null }))).toEqual({
      type: "status",
      stage: "roteando",
      route: null,
    });
    expect(lerEvento(bloco({ type: "status", stage: "consultando_grafo", route: "ferramenta" }))).toEqual({
      type: "status",
      stage: "consultando_grafo",
      route: "ferramenta",
    });
    expect(lerEvento(bloco({ type: "token", text: "Olá" }))).toEqual({ type: "token", text: "Olá" });
    expect(
      lerEvento(bloco({ type: "title", title: "Tipos de ativo", provisional: true, source: "regra" })),
    ).toEqual({
      type: "title",
      title: "Tipos de ativo",
      provisional: true,
    });
    expect(lerEvento(bloco({ type: "error", code: "llm_indisponivel", message: "Sem crédito." }))).toEqual({
      type: "error",
      code: "llm_indisponivel",
      message: "Sem crédito.",
    });
  });

  it("guarda das citações e da verificação só o que a tela usa", () => {
    const citacao = {
      ref: "Dossie:CT-001",
      label: "Dossie",
      status: null,
      origem: null,
      texto: null,
      props: {},
    };
    expect(lerEvento(bloco({ type: "citations", citations: [citacao] }))).toEqual({
      type: "citations",
      citations: [citacao],
    });
    const passo = { camada: 1, regra: "citacao_existe", ok: true, detalhe: null, refs: [] };
    expect(
      lerEvento(
        bloco({ type: "verification", steps: [passo], confidence: 0.9, confidence_components: { s: 0.9 } }),
      ),
    ).toEqual({ type: "verification", steps: [passo], confidence: 0.9 });
  });

  it("no done, descarta o que não é do perfil público, se chegar: Cypher, custo e versões de prompt", () => {
    const evento = lerEvento(
      bloco({
        type: "done",
        result: {
          answer: "Resposta.",
          claims: [],
          citations: [],
          tables: [],
          queries: [{ ref: "Consulta:1", cypher: "MATCH (n) RETURN n", params: {} }],
          verification: [],
          confidence: 0,
          confidence_components: {},
          route: ["ferramenta"],
          usage: { cost_usd: 0.0123, by_model: [{ model: "modelo-interno", calls: 1 }] },
          latency_ms: { total: 800 },
          prompt_versions: { gerador: "3" },
          versao_carga: "2026-12-20",
          agent_version: "respostas-0.4",
          abstained: true,
          abstention_reason: "fora_de_escopo",
          cache: { hit: false },
        },
      }),
    );
    expect(evento).toEqual({
      type: "done",
      result: {
        answer: "Resposta.",
        claims: [],
        citations: [],
        tables: [],
        verification: [],
        confidence: 0,
        abstention_reason: "fora_de_escopo",
      },
    });
    expect(JSON.stringify(evento)).not.toMatch(/cypher|MATCH|cost_usd|modelo-interno|prompt_versions/);
  });

  it("devolve null para um tipo que este cliente ainda não conhece", () => {
    expect(lerEvento(bloco({ type: "heartbeat" }))).toBeNull();
  });

  it("recusa o que não é JSON, o que não tem type e o evento conhecido com forma errada", () => {
    expect(() => lerEvento({ evento: "token", dados: "{pela metade" })).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco("texto solto"))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ text: "sem tipo" }))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ type: "token", text: 7 }))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ type: "status" }))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ type: "citations", citations: "nenhuma" }))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ type: "verification", steps: [], confidence: "alta" }))).toThrow(
      EventoInvalido,
    );
    expect(() => lerEvento(bloco({ type: "title", title: "", provisional: true }))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ type: "error", message: "sem código" }))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ type: "done" }))).toThrow(EventoInvalido);
    expect(() => lerEvento(bloco({ type: "done", result: { answer: "x" } }))).toThrow(EventoInvalido);
  });

  it("a mensagem do erro de leitura não repete o conteúdo recebido", () => {
    try {
      lerEvento({ evento: "token", dados: '{"type":"token","text":{"segredo":"valor"}}' });
      expect.unreachable();
    } catch (erro) {
      expect(String(erro)).not.toContain("valor");
    }
  });
});

describe("o done do mock", () => {
  // A lista permitida da API (api/perfil_publico.py, #137). O mock não manda nada além dela.
  const PERFIL_PUBLICO = [
    "abstained",
    "abstention_reason",
    "answer",
    "citations",
    "claims",
    "confidence",
    "tables",
    "verification",
  ];
  const camposDoDone = (eventos: { type: string }[]) => {
    const fim = eventos.at(-1) as { type: string; result?: Record<string, unknown> } | undefined;
    expect(fim?.type).toBe("done");
    return Object.keys(fim?.result ?? {}).sort();
  };

  it("sai no perfil público da API, na resposta e na abstenção", () => {
    const resposta = roteiro("Quais tipos de ativo existem?", { primeiroTurno: true, tentativa: 1 });
    const abstencao = roteiro("Quanto de imposto vou pagar?", { primeiroTurno: false, tentativa: 1 });
    expect(camposDoDone(resposta.eventos)).toEqual(PERFIL_PUBLICO);
    expect(camposDoDone(abstencao.eventos)).toEqual(PERFIL_PUBLICO);
    expect(abstencao.eventos.at(-1)).toMatchObject({ result: { abstained: true } });
    expect(resposta.eventos.at(-1)).toMatchObject({ result: { abstained: false } });
  });

  it("a reemissão de um turno já respondido também", () => {
    const { resultado } = roteiro("Quais tipos de ativo existem?", { primeiroTurno: false, tentativa: 1 });
    if (resultado === null) throw new Error("o roteiro deveria ter respondido");
    expect(camposDoDone(reemissao(resultado))).toEqual(PERFIL_PUBLICO);
  });

  it("nenhum evento do stream leva metadado interno", () => {
    const { eventos } = roteiro("Quais tipos de ativo existem?", { primeiroTurno: true, tentativa: 1 });
    expect(JSON.stringify(eventos)).not.toMatch(
      /cypher|MATCH \(|cost_usd|prompt_versions|agent_version|latency_ms/,
    );
  });
});
