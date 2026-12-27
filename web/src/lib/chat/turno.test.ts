import { describe, expect, it } from "vitest";
import type { Mensagem, MensagemAssistente, MensagemUsuario } from "@/lib/api/tipos";
import { CPF_OCULTO } from "./cpf";
import type { EventoChat, ResultadoDaResposta } from "./eventos";
import {
  avancar,
  comDeixadas,
  deixarPergunta,
  emAndamento,
  mensagensDoTurno,
  mensagensVisiveis,
  reenviavel,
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

  it("um título provisório que chega depois do definitivo não o substitui", () => {
    const definitivo = evento({ type: "title", title: "Tipos de ativo", provisional: false });
    const atrasado = evento({ type: "title", title: "Quais tipos de ativo existem", provisional: true });
    expect(aplicar(pendente(), definitivo, atrasado).titulo).toEqual({
      texto: "Tipos de ativo",
      provisorio: false,
    });
    // Outro definitivo ainda vale: é a API corrigindo o título.
    const outro = evento({ type: "title", title: "Ativos e contribuintes", provisional: false });
    expect(aplicar(pendente(), definitivo, outro).titulo?.texto).toBe("Ativos e contribuintes");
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

  it("põe no fim o turno que a conversa ainda não tem", () => {
    const turno = pendente();
    expect(mensagensVisiveis(doServidor, turno)).toEqual([...doServidor, ...mensagensDoTurno(turno)]);
  });

  describe("outra aba perguntou depois deste turno, e a conversa já tem os dois", () => {
    const [guardada] = mensagensDoTurno(pendente()).map((m) => ({ ...m, id: 4810 }));
    const conversa = [
      ...doServidor.map((m) => ({ ...m, turno_id: "b".repeat(32) })),
      { ...guardada!, estado: "interrompida" as const },
      ...doServidor,
    ];
    const naOrdem = (turno: Turno) =>
      mensagensVisiveis(conversa, turno).map((m) => `${m.turno_id === TURNO ? "este" : "outro"}:${m.papel}`);
    const ANTES = ["outro:user", "outro:assistant"];
    const DEPOIS = ["outro:user", "outro:assistant"];
    const interrompido = avancar(pendente(), { tipo: "interrompido", motivo: "usuario" });

    it("parado ou em andamento, ele fica no lugar dele", () => {
      const reenviado = avancar(interrompido, { tipo: "reenviado" });
      for (const turno of [
        interrompido,
        reenviado,
        aplicar(reenviado, STATUS),
        aplicar(reenviado, CITACOES),
      ]) {
        expect(naOrdem(turno), turno.fase).toEqual([...ANTES, "este:user", ...DEPOIS]);
      }
    });

    it("a resposta entra logo depois da pergunta dele, como na API", () => {
      const respondido = aplicar(interrompido, { tipo: "reenviado" }, FIM);
      expect(naOrdem(respondido)).toEqual([...ANTES, "este:user", "este:assistant", ...DEPOIS]);
    });
  });

  it("não repete o turno que o servidor também já tem: a pergunta é a dele, com o estado local", () => {
    // O servidor guardou a pergunta com erro; a tela está reenviando o mesmo turno.
    const noServidor = mensagensDoTurno(avancar(pendente(), ERRO)).map((m) => ({
      ...m,
      id: 4810,
      criada_em: "2026-12-22T17:29:58.000Z",
      request_id: "req-1",
    }));
    const reenviando = avancar(avancar(pendente(), ERRO), { tipo: "reenviado" });
    const visiveis = mensagensVisiveis([...doServidor, ...noServidor], reenviando);
    expect(visiveis).toHaveLength(3);
    expect(visiveis[2]).toEqual({ ...noServidor[0], estado: "pendente", erro_codigo: null });
  });

  describe("a conversa já tem a resposta do turno que a aba deu por parado (a API terminou sem ela ver)", () => {
    const noServidor = mensagensDoTurno(avancar(pendente(), FIM)).map((m) => ({ ...m, id: 4810 + m.id }));
    const conversa = [...doServidor, ...noServidor];
    const parados = [
      avancar(pendente(), { tipo: "interrompido", motivo: "conexao" }),
      avancar(pendente(), { tipo: "interrompido", motivo: "usuario" }),
      avancar(pendente(), ERRO),
    ];

    it("o turno parado não esconde a resposta: vale o que a conversa tem", () => {
      for (const turno of parados) {
        expect(mensagensVisiveis(conversa, turno), turno.fase).toBe(conversa);
      }
    });

    it("a nova tentativa, enquanto anda, aparece no lugar da resposta", () => {
      for (const parado of parados) {
        const visiveis = mensagensVisiveis(conversa, avancar(parado, { tipo: "reenviado" }));
        expect(visiveis.map((m) => m.papel)).toEqual(["user", "assistant", "user"]);
        expect(visiveis[2]).toMatchObject({ id: noServidor[0]?.id, estado: "pendente" });
      }
    });

    it("sem a resposta na conversa, o turno parado segue aparecendo como parou", () => {
      const soAPergunta = [...doServidor, { ...noServidor[0]!, estado: "pendente" as const }];
      const visiveis = mensagensVisiveis(soAPergunta, parados[0]!);
      expect(visiveis.map((m) => m.papel)).toEqual(["user", "assistant", "user"]);
      expect(visiveis[2]).toMatchObject({ estado: "interrompida" });
    });
  });

  it("respondido, a resposta local entra no lugar da que o servidor tinha do mesmo turno", () => {
    const noServidor = mensagensDoTurno(avancar(pendente(), FIM)).map((m) => ({ ...m, id: 4810 + m.id }));
    const visiveis = mensagensVisiveis([...doServidor, ...noServidor], avancar(pendente(), FIM));
    expect(visiveis.map((m) => `${m.papel}:${m.id}`)).toEqual([
      "user:-17",
      "assistant:-18",
      "user:4809",
      "assistant:-2",
    ]);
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

describe("a pergunta parada que deu lugar a outra", () => {
  const turnoDe = (letra: string, ...acoes: AcaoDoTurno[]) =>
    aplicar(
      novoTurno({
        turnoId: letra.repeat(32),
        conversaId: CONVERSA,
        pergunta: `Pergunta ${letra}?`,
        ordem: letra.charCodeAt(0),
        inicio: INICIO,
      }),
      ...acoes,
    );
  const respondida = (letra: string) => mensagensDoTurno(turnoDe(letra, FIM));
  const parada = (letra: string) => turnoDe(letra, { tipo: "interrompido", motivo: "conexao" });
  const conteudos = (mensagens: Mensagem[]) => mensagens.map((m) => m.conteudo);

  /** A tela com a conversa da API e o turno parado no fim, e o que ela guarda dele. */
  function deixar(daApi: Mensagem[], letra: string, antes = comDeixadas(daApi, [])) {
    return deixarPergunta(mensagensVisiveis(antes, parada(letra)), parada(letra))!;
  }

  it("a que a API não tem volta para o lugar dela, uma depois da outra", () => {
    const daApi = respondida("a");
    const b = deixar(daApi, "b");
    const c = deixar(daApi, "c", comDeixadas(daApi, [b]));
    expect(b).toMatchObject({ motivo: "conexao", mensagem: { estado: "interrompida" } });

    const releitura = [...daApi, ...respondida("d")];
    const naTela = comDeixadas(releitura, [b, c]);
    expect(conteudos(naTela)).toEqual([
      "Pergunta a?",
      "Resposta final.",
      "Pergunta b?",
      "Pergunta c?",
      "Pergunta d?",
      "Resposta final.",
    ]);
    // É a mesma mensagem que estava na tela: ela não é redesenhada.
    expect(naTela[2]).toBe(b.mensagem);
    // A `b` é de uma visita anterior e a releitura a levou: a `c` continua depois da resposta da `a`.
    expect(conteudos(comDeixadas(releitura, [c])).indexOf("Pergunta c?")).toBe(2);
  });

  it("a primeira da conversa volta para o começo", () => {
    const b = deixar([], "b");
    expect(conteudos(comDeixadas(respondida("d"), [b]))).toEqual([
      "Pergunta b?",
      "Pergunta d?",
      "Resposta final.",
    ]);
  });

  it("a que a API tem é a dela, e nada muda nas mensagens", () => {
    const b = deixar(respondida("a"), "b");
    const daApi = [...respondida("a"), ...respondida("b"), ...respondida("d")];
    expect(comDeixadas(daApi, [b])).toBe(daApi);
    expect(comDeixadas(daApi, [])).toBe(daApi);
  });

  it("guarda o motivo só da interrompida; o erro já está na mensagem", () => {
    const comErro = turnoDe("b", {
      tipo: "falhou",
      erro: { codigo: "llm_indisponivel", saida: "reenviar", tentarEmSegundos: null },
    });
    const b = deixarPergunta(mensagensVisiveis([], comErro), comErro);
    expect(b).toMatchObject({ motivo: undefined, mensagem: { erro_codigo: "llm_indisponivel" } });
    expect(deixarPergunta([], comErro)).toBeNull();
  });
});

describe("pergunta com CPF", () => {
  /** CPF sintético, com dígito verificador válido: o mesmo dos testes da API. */
  const CPF = "529.982.247-25";
  const SO_DIGITOS = CPF.replace(/\D/g, "");
  const ESCRITA = `Pendências do CPF ${CPF}?`;
  const SEM_CPF = `Pendências do CPF ${CPF_OCULTO}?`;
  /** Como a API guarda a pergunta: o CPF vira um token que só ela sabe calcular. */
  const DA_API = `Pendências do CPF <cpf:${"ab12".repeat(16)}>?`;

  const comCpf = (pergunta = ESCRITA) =>
    novoTurno({ turnoId: TURNO, conversaId: CONVERSA, pergunta, ordem: 1, inicio: INICIO });
  const temCpf = (mensagens: Mensagem[]) => {
    const tudo = JSON.stringify(mensagens);
    return tudo.includes(CPF) || tudo.includes(SO_DIGITOS);
  };
  const emCadaFase = (turno: Turno): Turno[] => [
    turno,
    avancar(turno, STATUS),
    aplicar(turno, STATUS, CITACOES, VERIFICACAO),
    avancar(turno, ERRO),
    avancar(turno, { tipo: "interrompido", motivo: "usuario" }),
    aplicar(turno, ERRO, { tipo: "reenviado" }),
    avancar(turno, FIM),
  ];

  it("o turno só guarda a pergunta sem o CPF: é ele que chega às telas, inteiro", () => {
    for (const turno of emCadaFase(comCpf())) {
      expect(turno.pergunta, turno.fase).toBe(SEM_CPF);
      const tudo = JSON.stringify(turno);
      expect(tudo.includes(CPF) || tudo.includes(SO_DIGITOS), turno.fase).toBe(false);
    }
  });

  it("o CPF não aparece nas mensagens em nenhuma fase, antes e depois do done", () => {
    for (const turno of emCadaFase(comCpf())) {
      const mensagens = mensagensDoTurno(turno);
      expect(temCpf(mensagens), turno.fase).toBe(false);
      expect(mensagens[0]?.conteudo, turno.fase).toBe(SEM_CPF);
      expect(temCpf(mensagensVisiveis([], turno)), turno.fase).toBe(false);
    }
  });

  it("nem escrito sem pontuação ou com um algarismo de outra escrita", () => {
    // U+0665 é o cinco arábico-índico.
    const grafias = [SO_DIGITOS, `\u0665${CPF.slice(1)}`, `\u0665${SO_DIGITOS.slice(1)}`];
    for (const grafia of grafias) {
      for (const turno of emCadaFase(comCpf(`Pendências do CPF ${grafia}?`))) {
        const mensagens = mensagensDoTurno(turno);
        expect(mensagens[0]?.conteudo, `${grafia} ${turno.fase}`).toBe(SEM_CPF);
        expect(JSON.stringify(mensagens)).not.toContain(grafia);
      }
    }
  });

  it("com a pergunta que a API guardou já na conversa, vale a dela, antes e depois do done", () => {
    // A conversa veio do servidor com a pergunta interrompida; a tela a está reenviando.
    const guardada: MensagemUsuario = {
      id: 4810,
      turno_id: TURNO,
      papel: "user",
      conteudo: DA_API,
      criada_em: "2026-12-22T17:29:58.000Z",
      request_id: "req-1",
      estado: "interrompida",
      erro_codigo: null,
    };
    const reenviando = aplicar(comCpf(), { tipo: "interrompido", motivo: "conexao" }, { tipo: "reenviado" });

    for (const turno of [reenviando, avancar(reenviando, STATUS), avancar(reenviando, ERRO)]) {
      const visiveis = mensagensVisiveis([guardada], turno);
      expect(visiveis, turno.fase).toHaveLength(1);
      expect(visiveis[0], turno.fase).toMatchObject({ id: 4810, conteudo: DA_API, request_id: "req-1" });
      expect(temCpf(visiveis), turno.fase).toBe(false);
    }
    expect(mensagensVisiveis([guardada], reenviando)[0]).toMatchObject({ estado: "pendente" });
    expect(mensagensVisiveis([guardada], avancar(reenviando, ERRO))[0]).toMatchObject({
      estado: "erro",
      erro_codigo: "llm_indisponivel",
    });

    const depois = mensagensVisiveis([guardada], avancar(reenviando, FIM));
    expect(depois.map((m) => m.papel)).toEqual(["user", "assistant"]);
    expect(depois[0]).toMatchObject({ id: 4810, conteudo: DA_API, estado: "respondida" });
    expect(temCpf(depois)).toBe(false);
  });
});

describe("reenviavel", () => {
  const falhou = (saida: "reenviar" | "entrar" | "nenhuma") =>
    avancar(pendente(), { tipo: "falhou", erro: { codigo: "x", saida, tentarEmSegundos: null } });

  it("o turno interrompido e o erro que a repetição resolve podem ser tentados de novo", () => {
    expect(reenviavel(avancar(pendente(), { tipo: "interrompido", motivo: "usuario" }))).toBe(true);
    expect(reenviavel(avancar(pendente(), { tipo: "interrompido", motivo: "conexao" }))).toBe(true);
    expect(reenviavel(avancar(pendente(), ERRO))).toBe(true);
    expect(reenviavel(falhou("reenviar"))).toBe(true);
  });

  it("em andamento, respondido, ou com erro que a repetição não resolve, não", () => {
    expect(reenviavel(pendente())).toBe(false);
    expect(reenviavel(avancar(pendente(), FIM))).toBe(false);
    expect(reenviavel(falhou("entrar"))).toBe(false);
    expect(reenviavel(falhou("nenhuma"))).toBe(false);
  });
});
