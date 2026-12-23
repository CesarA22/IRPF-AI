import { describe, expect, it } from "vitest";
import type { MensagemAssistente, MensagemUsuario } from "@/lib/api/tipos";
import type { EventoChat, ResultadoDaResposta } from "./eventos";
import {
  avancar,
  emAndamento,
  mensagensDoTurno,
  mensagensVisiveis,
  novoTurno,
  type AcaoDoTurno,
  type Turno,
} from "./turno";

const INICIO = "2026-12-22T17:30:00.000Z";
const TURNO = "0a1b2c3d4e5f60718293a4b5c6d7e8f9";
const CONVERSA = "f0e1d2c3b4a5f6e7d8c9b0a1f2e3d4c5";

const pendente = () =>
  novoTurno({ turnoId: TURNO, conversaId: CONVERSA, pergunta: "Pergunta?", ordem: 1, inicio: INICIO });
const evento = (e: EventoChat): AcaoDoTurno => ({ tipo: "evento", evento: e });
const aplicar = (turno: Turno, ...acoes: AcaoDoTurno[]) => acoes.reduce(avancar, turno);

const RESULTADO: ResultadoDaResposta = {
  answer: "Resposta final.",
  claims: [
    {
      texto: "Fato.",
      citacoes: ["Dossie:CT-001"],
      natureza: "fato_grafo",
      origem: "codigo",
      confianca: 1,
      sinalizacoes: [],
    },
  ],
  citations: [{ ref: "Dossie:CT-001", label: "Dossie", status: null, origem: null, texto: null, props: {} }],
  tables: [],
  verification: [{ camada: 1, regra: "citacao_existe", ok: true, detalhe: null, refs: [] }],
  confidence: 0.9,
  abstention_reason: null,
};

const STATUS = evento({ type: "status", stage: "consultando_grafo", route: "ferramenta" });
const CITACOES = evento({ type: "citations", citations: RESULTADO.citations });
const VERIFICACAO = evento({ type: "verification", steps: RESULTADO.verification, confidence: 0.9 });
const FIM = evento({ type: "done", result: RESULTADO });
const ERRO = evento({ type: "error", code: "llm_indisponivel", message: "Sem crédito." });

describe("avancar", () => {
  it("começa pendente, na primeira tentativa", () => {
    expect(pendente()).toMatchObject({ fase: "pendente", tentativa: 1, titulo: null, conversaId: CONVERSA });
  });

  it("segue a ordem do contrato: pendente, verificando, recebendo, respondida", () => {
    let turno = avancar(pendente(), evento({ type: "status", stage: "roteando", route: null }));
    expect(turno).toMatchObject({ fase: "verificando", etapa: "roteando", rota: null });

    turno = avancar(turno, STATUS);
    expect(turno).toMatchObject({ fase: "verificando", etapa: "consultando_grafo", rota: "ferramenta" });

    turno = avancar(turno, CITACOES);
    expect(turno).toMatchObject({
      fase: "recebendo",
      texto: "",
      citacoes: RESULTADO.citations,
      confianca: null,
    });

    turno = avancar(turno, VERIFICACAO);
    expect(turno).toMatchObject({ fase: "recebendo", confianca: 0.9, verificacao: RESULTADO.verification });

    turno = aplicar(
      turno,
      evento({ type: "token", text: "Resposta " }),
      evento({ type: "token", text: "final." }),
    );
    expect(turno).toMatchObject({
      fase: "recebendo",
      texto: "Resposta final.",
      citacoes: RESULTADO.citations,
    });

    turno = avancar(turno, FIM);
    expect(turno).toMatchObject({ fase: "respondida", resultado: RESULTADO });
  });

  it("a reemissão de um turno já respondido não tem status: vai de pendente a recebendo", () => {
    const turno = aplicar(
      pendente(),
      CITACOES,
      VERIFICACAO,
      evento({ type: "token", text: "Resposta final." }),
    );
    expect(turno).toMatchObject({ fase: "recebendo", texto: "Resposta final." });
    expect(avancar(turno, FIM).fase).toBe("respondida");
  });

  it("enquanto verifica não há texto: o estado nem tem onde guardá-lo", () => {
    const turno = avancar(pendente(), STATUS);
    expect(turno.fase).toBe("verificando");
    expect("texto" in turno).toBe(false);
  });

  it("um status atrasado não tira o texto que já está na tela", () => {
    const recebendo = aplicar(pendente(), VERIFICACAO, evento({ type: "token", text: "Texto" }));
    expect(avancar(recebendo, STATUS)).toBe(recebendo);
  });

  it("sem texto ainda, um novo status volta a mostrar a etapa: a verificação não terminou", () => {
    // A API pode rever a resposta depois de mandar citações: o que chegou antes deixa de valer.
    const revendo = aplicar(
      pendente(),
      CITACOES,
      VERIFICACAO,
      evento({ type: "status", stage: "revisando", route: null }),
    );
    expect(revendo).toMatchObject({ fase: "verificando", etapa: "revisando" });
    expect("citacoes" in revendo).toBe(false);
    expect(aplicar(revendo, VERIFICACAO, evento({ type: "token", text: "Texto" }))).toMatchObject({
      fase: "recebendo",
      texto: "Texto",
      citacoes: [],
    });
  });

  it("o título acompanha o turno sem mudar a fase", () => {
    const provisorio = evento({ type: "title", title: "Tipos de ativo existem", provisional: true });
    const definitivo = evento({ type: "title", title: "Tipos de ativo", provisional: false });
    let turno = avancar(pendente(), provisorio);
    expect(turno).toMatchObject({
      fase: "pendente",
      titulo: { texto: "Tipos de ativo existem", provisorio: true },
    });
    turno = aplicar(turno, STATUS, definitivo);
    expect(turno).toMatchObject({
      fase: "verificando",
      titulo: { texto: "Tipos de ativo", provisorio: false },
    });
    expect(avancar(turno, FIM)).toMatchObject({ fase: "respondida", titulo: { texto: "Tipos de ativo" } });
  });

  it("error em qualquer fase termina em erro, com o código e a saída", () => {
    for (const antes of [pendente(), avancar(pendente(), STATUS), aplicar(pendente(), VERIFICACAO)]) {
      expect(avancar(antes, ERRO)).toMatchObject({
        fase: "erro",
        erro: { codigo: "llm_indisponivel", saida: "reenviar" },
      });
    }
  });

  it("falha antes do stream e interrupção também são finais", () => {
    const falha: AcaoDoTurno = {
      tipo: "falhou",
      erro: { codigo: "conversa_nao_encontrada", saida: "nenhuma", tentarEmSegundos: null },
    };
    expect(avancar(pendente(), falha)).toMatchObject({
      fase: "erro",
      erro: { codigo: "conversa_nao_encontrada" },
    });
    expect(avancar(avancar(pendente(), STATUS), { tipo: "interrompido", motivo: "usuario" })).toMatchObject({
      fase: "interrompida",
      motivo: "usuario",
    });
  });

  it("depois do final, nenhum evento muda o turno", () => {
    const respondida = avancar(pendente(), FIM);
    const comErro = avancar(pendente(), ERRO);
    const parada = avancar(pendente(), { tipo: "interrompido", motivo: "conexao" });
    for (const final of [respondida, comErro, parada]) {
      for (const acao of [
        STATUS,
        CITACOES,
        FIM,
        ERRO,
        { tipo: "interrompido", motivo: "usuario" } as const,
      ]) {
        expect(avancar(final, acao)).toBe(final);
      }
    }
  });

  it("reenviar volta a pendente com o mesmo turno_id, sem o que tinha chegado", () => {
    const comTitulo = avancar(pendente(), evento({ type: "title", title: "Título", provisional: true }));
    const parada = aplicar(comTitulo, VERIFICACAO, evento({ type: "token", text: "pela meta" }), {
      tipo: "interrompido",
      motivo: "conexao",
    });
    const reenviado = avancar(parada, { tipo: "reenviado" });
    expect(reenviado).toEqual({ ...comTitulo, tentativa: 2 });
    expect(reenviado.turnoId).toBe(TURNO);
  });

  it("um turno respondido não é reenviado", () => {
    const respondida = avancar(pendente(), FIM);
    expect(avancar(respondida, { tipo: "reenviado" })).toBe(respondida);
  });

  it("guarda o id da conversa quando a API o devolve", () => {
    const semConversa = novoTurno({
      turnoId: TURNO,
      conversaId: null,
      pergunta: "Pergunta?",
      ordem: 1,
      inicio: INICIO,
    });
    const aberto = avancar(semConversa, { tipo: "aberto", conversaId: CONVERSA });
    expect(aberto).toMatchObject({ fase: "pendente", conversaId: CONVERSA });
    expect(avancar(avancar(aberto, FIM), { tipo: "aberto", conversaId: "outra" }).conversaId).toBe(CONVERSA);
  });
});

describe("emAndamento", () => {
  it("vale nas três fases anteriores ao final", () => {
    expect(emAndamento(pendente())).toBe(true);
    expect(emAndamento(avancar(pendente(), STATUS))).toBe(true);
    expect(emAndamento(avancar(pendente(), VERIFICACAO))).toBe(true);
    expect(emAndamento(avancar(pendente(), FIM))).toBe(false);
    expect(emAndamento(avancar(pendente(), ERRO))).toBe(false);
    expect(emAndamento(null)).toBe(false);
  });
});

describe("mensagensDoTurno", () => {
  it("em andamento, é só a pergunta, pendente", () => {
    for (const turno of [pendente(), avancar(pendente(), STATUS), aplicar(pendente(), VERIFICACAO)]) {
      expect(mensagensDoTurno(turno)).toEqual([
        {
          id: -1,
          turno_id: TURNO,
          papel: "user",
          conteudo: "Pergunta?",
          criada_em: INICIO,
          request_id: null,
          estado: "pendente",
          erro_codigo: null,
        },
      ]);
    }
  });

  it("respondida, é a pergunta e a resposta, no formato das mensagens da conversa", () => {
    const [pergunta, resposta] = mensagensDoTurno(avancar(pendente(), FIM)) as [
      MensagemUsuario,
      MensagemAssistente,
    ];
    expect(pergunta).toMatchObject({ id: -1, papel: "user", estado: "respondida", erro_codigo: null });
    expect(resposta).toEqual({
      id: -2,
      turno_id: TURNO,
      papel: "assistant",
      conteudo: "Resposta final.",
      criada_em: INICIO,
      request_id: null,
      afirmacoes: RESULTADO.claims,
      citacoes: RESULTADO.citations,
      tabelas: RESULTADO.tables,
      verificacao: RESULTADO.verification,
      confianca: 0.9,
      abstencao: null,
    });
  });

  it("com erro ou interrompida, a pergunta leva o estado e o código", () => {
    expect(mensagensDoTurno(avancar(pendente(), ERRO))).toMatchObject([
      { estado: "erro", erro_codigo: "llm_indisponivel" },
    ]);
    expect(mensagensDoTurno(avancar(pendente(), { tipo: "interrompido", motivo: "usuario" }))).toMatchObject([
      { estado: "interrompida", erro_codigo: null },
    ]);
  });

  it("turnos diferentes nunca repetem id de mensagem", () => {
    const outro = novoTurno({
      turnoId: "b".repeat(32),
      conversaId: CONVERSA,
      pergunta: "Outra?",
      ordem: 2,
      inicio: INICIO,
    });
    const ids = [...mensagensDoTurno(avancar(pendente(), FIM)), ...mensagensDoTurno(avancar(outro, FIM))].map(
      (m) => m.id,
    );
    expect(new Set(ids).size).toBe(4);
    expect(ids.every((id) => id < 0)).toBe(true);
  });
});

describe("mensagensVisiveis", () => {
  const doServidor = mensagensDoTurno(
    avancar(
      novoTurno({
        turnoId: "c".repeat(32),
        conversaId: CONVERSA,
        pergunta: "Antiga?",
        ordem: 9,
        inicio: INICIO,
      }),
      FIM,
    ),
  );

  it("sem turno local, é o que veio do servidor", () => {
    expect(mensagensVisiveis(doServidor, null)).toBe(doServidor);
  });

  it("põe o turno local no fim", () => {
    const turno = pendente();
    expect(mensagensVisiveis(doServidor, turno)).toEqual([...doServidor, ...mensagensDoTurno(turno)]);
  });

  it("não repete o turno que o servidor também já tem: vale o local", () => {
    // O servidor guardou a pergunta com erro; a tela está reenviando o mesmo turno.
    const noServidor = mensagensDoTurno(avancar(pendente(), ERRO)).map((m) => ({ ...m, id: 4810 }));
    const reenviando = avancar(avancar(pendente(), ERRO), { tipo: "reenviado" });
    const visiveis = mensagensVisiveis([...doServidor, ...noServidor], reenviando);
    expect(visiveis.filter((m) => m.turno_id === TURNO)).toEqual(mensagensDoTurno(reenviando));
    expect(visiveis).toHaveLength(3);
  });

  it("turno de outra conversa não entra", () => {
    const deOutra = novoTurno({
      turnoId: TURNO,
      conversaId: "outra",
      pergunta: "x",
      ordem: 3,
      inicio: INICIO,
    });
    expect(mensagensVisiveis(doServidor, deOutra, CONVERSA)).toBe(doServidor);
  });
});
