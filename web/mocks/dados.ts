/**
 * Dados SINTÉTICOS para desenvolvimento, testes e capturas. Nada aqui vem de cliente real:
 * os dossiês CT-00x e os códigos TI-... são os do seed sintético do repositório.
 * O formato segue o contrato das issues #59 e #60 (src/lib/api/tipos.ts).
 */
import casosDoRetrato from "../src/test/retrato-publico.casos.json" with { type: "json" };
import type {
  Afirmacao,
  Citacao,
  CitacaoPublica,
  Compartilhado,
  Conversa,
  ConversaResumo,
  Mensagem,
  Tabela,
  TituloOrigem,
} from "../src/lib/api/tipos.ts";

const MINUTO = 60_000;
const HORA = 60 * MINUTO;
const DIA = 24 * HORA;

export const ID_DEMO = "a1f0c3d2e4b5a6978877f6e5d4c3b2a1";
export const ID_ABSTENCAO = "b2e1d4c3f5a6b7089988a7f6e5d4c3b2";
export const ID_ERRO = "c3d2e5f4a6b7c8190a99b8a7f6e5d4c3";
/** A conversa de exemplo que tem link público. */
export const ID_COMPARTILHADA = "d4e3f6a5b7c8d92a1b0ac9b8a7f6e5d4";
/** O token do link dela. Tem o formato da API (43 caracteres de base64 de URL) e nenhum segredo. */
export const TOKEN_COMPARTILHADO = "link_publico_de_exemplo_somente_leitura_001";
/** O token do retrato hostil (`compartilhadoHostil`), que não é de conversa nenhuma. */
export const TOKEN_HOSTIL = "link_publico_hostil_com_cpf_no_markdown_001";

interface Semente {
  id: string;
  titulo: string;
  /** Há quanto tempo foi a última mensagem, em milissegundos. */
  idade: number;
  origem?: TituloOrigem;
  arquivada?: boolean;
  compartilhada?: boolean;
}

const SEMENTES: Semente[] = [
  { id: ID_DEMO, titulo: "Tipos de ativo por contribuinte", idade: 12 * MINUTO },
  { id: ID_ABSTENCAO, titulo: "Cálculo do imposto devido", idade: 50 * MINUTO },
  { id: ID_ERRO, titulo: "Pendências do dossiê CT-001", idade: 3 * HORA, origem: "provisorio" },
  {
    id: ID_COMPARTILHADA,
    titulo: "Ranking de complexidade dos dossiês",
    idade: DIA + 2 * HORA,
    compartilhada: true,
  },
  {
    id: "e5f4a7b6c8d9e03b2c1bdac9b8a7f6e5",
    titulo: "Documentos exigidos para imóvel",
    idade: DIA + 5 * HORA,
  },
  { id: "f6a5b8c7d9e0f14c3d2cebdac9b8a7f6", titulo: "Itens sem documento em CT-004", idade: 3 * DIA },
  {
    id: "a7b6c9d8e0f1a25d4e3dfcebdac9b8a7",
    titulo: "Base legal da verificação V-012",
    idade: 4 * DIA,
    origem: "manual",
  },
  { id: "b8c7d0e9f1a2b36e5f4e0dfcebdac9b8", titulo: "Seções da declaração e fichas", idade: 5 * DIA },
  { id: "c9d8e1f0a2b3c47f6a5f1e0dfcebdac9", titulo: "Aplicações no exterior e Lei 14.754", idade: 6 * DIA },
  {
    id: "d0e9f2a1b3c4d58a7b6a2f1e0dfcebda",
    titulo: "Ganho de capital na alienação de imóvel",
    idade: 12 * DIA,
  },
  { id: "e1f0a3b2c4d5e69b8c7b3a2f1e0dfceb", titulo: "Doações entre familiares", idade: 19 * DIA },
  { id: "f2a1b4c3d5e6f70c9d8c4b3a2f1e0dfc", titulo: "Rendimentos isentos de PGBL", idade: 26 * DIA },
  { id: "a3b2c5d4e6f7a81d0e9d5c4b3a2f1e0d", titulo: "DARF 6015 em renda variável", idade: 41 * DIA },
  { id: "b4c3d6e5f7a8b92e1f0e6d5c4b3a2f1e", titulo: "Dependentes e pensão alimentícia", idade: 58 * DIA },
  {
    id: "c5d4e7f6a8b9c03f2a1f7e6d5c4b3a2f",
    titulo: "Carnê-leão de aluguéis",
    idade: 9 * DIA,
    arquivada: true,
  },
  {
    id: "d6e5f8a7b9c0d14a3b2a8f7e6d5c4b3a",
    titulo: "Conferência do informe de rendimentos",
    idade: 33 * DIA,
    arquivada: true,
  },
];

export function conversasDeExemplo(agora: Date): ConversaResumo[] {
  return SEMENTES.map((s) => {
    const atualizada = new Date(agora.getTime() - s.idade).toISOString();
    return {
      id: s.id,
      titulo: s.titulo,
      titulo_origem: s.origem ?? "automatico",
      arquivada: s.arquivada ?? false,
      compartilhada: s.compartilhada ?? false,
      criada_em: new Date(agora.getTime() - s.idade - 4 * MINUTO).toISOString(),
      atualizada_em: atualizada,
    };
  }).sort((a, b) => b.atualizada_em.localeCompare(a.atualizada_em));
}

// --------------------------------------------------------------- resposta da demo

interface TipoDeAtivo {
  codigo: string;
  nome: string;
  descricao: string;
  itens: number;
  dossies: string[];
  proposto?: boolean;
}

const TIPOS: TipoDeAtivo[] = [
  {
    codigo: "TI-CONTA-APLICACAO",
    nome: "Conta bancária ou aplicação financeira",
    descricao: "Depósito em conta, poupança, renda fixa, fundos e demais aplicações mantidas no Brasil.",
    itens: 14,
    dossies: ["CT-001", "CT-002", "CT-003", "CT-004"],
  },
  {
    codigo: "TI-IMOVEL",
    nome: "Imóvel",
    descricao: "Imóvel residencial, comercial, terreno ou imóvel em construção.",
    itens: 7,
    dossies: ["CT-001", "CT-002", "CT-004"],
  },
  {
    codigo: "TI-ACOES-CUSTODIA",
    nome: "Ações e ativos em custódia",
    descricao: "Ações, cotas de fundos listados e outros ativos custodiados em corretora no Brasil.",
    itens: 6,
    dossies: ["CT-001", "CT-003"],
  },
  {
    codigo: "TI-CRIPTOATIVO",
    nome: "Criptoativo",
    descricao: "Criptomoedas e outros ativos digitais, declarados pelo custo de aquisição.",
    itens: 0,
    dossies: [],
    proposto: true,
  },
];

const DOSSIES = ["CT-001", "CT-002", "CT-003", "CT-004"];

function listaPt(nomes: string[]): string {
  if (nomes.length <= 1) return nomes.join("");
  return `${nomes.slice(0, -1).join(", ")} e ${nomes.at(-1)}`;
}

function plural(n: number, um: string, varios: string): string {
  return `${n} ${n === 1 ? um : varios}`;
}

export function respostaDaDemo(): Pick<
  Extract<Mensagem, { papel: "assistant" }>,
  "afirmacoes" | "citacoes" | "tabelas" | "conteudo"
> {
  const citacoes: Citacao[] = [
    {
      ref: "Consulta:1",
      label: "Consulta",
      status: null,
      origem: null,
      texto: null,
      props: {
        ferramenta: "tipos_de_ativo_e_contribuintes",
        linhas: TIPOS.length,
        derivacao: "itens e dossiês distintos contados em código a partir de `usos`",
      },
    },
    ...TIPOS.map<Citacao>((t) => ({
      ref: `TipoItem:${t.codigo}`,
      label: "TipoItem",
      status: t.proposto ? "proposto" : "aprovado",
      origem: t.proposto ? "llm" : "manual",
      // Como na API: nó de referência não tem trecho, e a descrição vem nas propriedades.
      texto: null,
      props: { codigo: t.codigo, nome: t.nome, natureza: "ativo", descricao: t.descricao },
    })),
    ...DOSSIES.map<Citacao>((d) => ({
      ref: `Dossie:${d}`,
      label: "Dossie",
      status: null,
      origem: null,
      texto: null,
      props: { id: d, exercicio: 2027, ano_calendario: 2026 },
    })),
  ];

  const emUso = TIPOS.filter((t) => t.dossies.length > 0).length;
  const afirmacoes: Afirmacao[] = [
    {
      texto: `A ontologia tem ${TIPOS.length} tipos de ativo (1 proposto, ainda não aprovado); ${emUso} aparecem em ao menos um dossiê.`,
      citacoes: ["Consulta:1"],
      natureza: "fato_grafo",
      origem: "codigo",
      confianca: 0.9,
      sinalizacoes: ["proposto"],
    },
    ...TIPOS.map<Afirmacao>((t) => ({
      texto: t.dossies.length
        ? `“${t.nome}” (${t.codigo}): ${plural(t.itens, "item", "itens")} em ${plural(t.dossies.length, "dossiê", "dossiês")}: ${listaPt(t.dossies)}.`
        : `“${t.nome}” (${t.codigo}): nenhum dossiê usa este tipo.`,
      citacoes: ["Consulta:1", `TipoItem:${t.codigo}`, ...t.dossies.map((d) => `Dossie:${d}`)],
      natureza: "fato_grafo",
      origem: "codigo",
      confianca: t.proposto ? 0.9 : 1,
      sinalizacoes: t.proposto ? ["proposto"] : [],
    })),
  ];

  const tabela: Tabela = {
    titulo: "Tipos de ativo e contribuintes que os usam",
    colunas: ["Tipo", "Código", "Natureza", "Status", "Itens", "Dossiês", "Quais"],
    linhas: TIPOS.map((t) => [
      t.nome,
      t.codigo,
      "ativo",
      t.proposto ? "proposto" : "aprovado",
      String(t.itens),
      String(t.dossies.length),
      listaPt(t.dossies) || "—",
    ]),
    citacoes_por_linha: TIPOS.map((t) => [
      "Consulta:1",
      `TipoItem:${t.codigo}`,
      ...t.dossies.map((d) => `Dossie:${d}`),
    ]),
  };

  return { afirmacoes, citacoes, tabelas: [tabela], conteudo: markdownDaResposta(afirmacoes, tabela) };
}

/** O mesmo markdown que o agente monta: afirmações em lista, tabela e a nota de proposto. */
function markdownDaResposta(afirmacoes: Afirmacao[], tabela: Tabela): string {
  const temProposto = afirmacoes.some((a) => a.sinalizacoes.includes("proposto"));
  return [
    afirmacoes
      .map((a) => `- ${a.texto}${a.sinalizacoes.includes("proposto") ? " _(proposto)_" : ""}`)
      .join("\n"),
    [
      `**${tabela.titulo}**`,
      "",
      `| ${tabela.colunas.join(" | ")} |`,
      `|${tabela.colunas.map(() => "---").join("|")}|`,
      ...tabela.linhas.map((l) => `| ${l.join(" | ")} |`),
    ].join("\n"),
    ...(temProposto ? ["_Itens marcados como proposto ainda não foram aprovados pelo escritório._"] : []),
  ].join("\n\n");
}

// ------------------------------------------------------------- resposta do ranking

interface Colocado {
  dossie: string;
  /** Titular sintético. No link público, o nome dele sai como `[nome]`. */
  titular: string;
  score: string;
  itens: number;
  tipos: number;
  naturezas: number;
  jurisdicoes: number;
  exterior: number;
  volume: string;
  familiares: number;
  /** Itens patrimoniais citados do dossiê. */
  citados: string[];
}

const RANKING: Colocado[] = [
  {
    dossie: "CT-004",
    titular: "Davi Duarte (sintético)",
    score: "5,0000",
    itens: 8,
    tipos: 6,
    naturezas: 4,
    jurisdicoes: 3,
    exterior: 3,
    volume: "R$ 11.215.400,00",
    familiares: 1,
    citados: ["apto-moema", "conta-zurique"],
  },
  {
    dossie: "CT-002",
    titular: "Bruna Barros (sintética)",
    score: "4,1346",
    itens: 6,
    tipos: 4,
    naturezas: 3,
    jurisdicoes: 2,
    exterior: 2,
    volume: "R$ 4.870.150,00",
    familiares: 0,
    citados: ["acoes-boreal"],
  },
  {
    dossie: "CT-001",
    titular: "Ana Almeida (sintética)",
    score: "2,9807",
    itens: 5,
    tipos: 3,
    naturezas: 3,
    jurisdicoes: 1,
    exterior: 0,
    volume: "R$ 2.310.000,00",
    familiares: 2,
    citados: ["casa-campinas"],
  },
  {
    dossie: "CT-003",
    titular: "Caio Castro (sintético)",
    score: "1,7520",
    itens: 3,
    tipos: 2,
    naturezas: 2,
    jurisdicoes: 1,
    exterior: 0,
    volume: "R$ 640.900,00",
    familiares: 0,
    citados: [],
  },
];

export function respostaDoRanking(): Pick<
  Extract<Mensagem, { papel: "assistant" }>,
  "afirmacoes" | "citacoes" | "tabelas" | "conteudo"
> {
  const refsDe = (c: Colocado) => [
    `Dossie:${c.dossie}`,
    ...c.citados.map((i) => `ItemPatrimonial:${c.dossie}/${i}`),
  ];
  const citacoes: Citacao[] = [
    {
      ref: "Consulta:1",
      label: "Consulta",
      status: null,
      origem: null,
      texto: null,
      props: {
        ferramenta: "dossies_mais_complexos",
        linhas: RANKING.length,
        derivacao: "score calculado em código a partir dos critérios de complexidade",
      },
    },
    ...RANKING.flatMap<Citacao>((c) => [
      {
        ref: `Dossie:${c.dossie}`,
        label: "Dossie",
        status: null,
        origem: null,
        texto: null,
        props: { id: c.dossie, exercicio: 2027, ano_calendario: 2026 },
      },
      ...c.citados.map<Citacao>((item) => ({
        ref: `ItemPatrimonial:${c.dossie}/${item}`,
        label: "ItemPatrimonial",
        status: null,
        origem: null,
        texto: null,
        props: { id: `${c.dossie}/${item}` },
      })),
    ]),
  ];

  const afirmacoes: Afirmacao[] = [
    {
      texto:
        "Critério: score ponderado, a soma de peso vezes o termo normalizado de cada critério entre os dossiês.",
      citacoes: ["Consulta:1"],
      natureza: "fato_grafo",
      origem: "codigo",
      confianca: 1,
      sinalizacoes: [],
    },
    ...RANKING.map<Afirmacao>((c, n) => ({
      texto: `${n + 1}o: ${c.dossie} (${c.titular}), com score ponderado igual a ${c.score}.`,
      citacoes: ["Consulta:1", ...refsDe(c)],
      natureza: "fato_grafo",
      origem: "codigo",
      confianca: 1,
      sinalizacoes: [],
    })),
  ];

  const tabela: Tabela = {
    titulo: `Dossiês mais complexos por score ponderado (top ${RANKING.length})`,
    colunas: [
      "Posição",
      "Dossiê",
      "Titular",
      "Score ponderado",
      "Ativos e passivos",
      "Diversidade de tipos",
      "Naturezas de fatos fiscais",
      "Jurisdições",
      "Itens no exterior",
      "Volume patrimonial",
      "Operações entre familiares",
    ],
    linhas: RANKING.map((c, n) => [
      String(n + 1),
      c.dossie,
      c.titular,
      c.score,
      String(c.itens),
      String(c.tipos),
      String(c.naturezas),
      String(c.jurisdicoes),
      String(c.exterior),
      c.volume,
      String(c.familiares),
    ]),
    citacoes_por_linha: RANKING.map((c) => ["Consulta:1", ...refsDe(c)]),
  };

  return { afirmacoes, citacoes, tabelas: [tabela], conteudo: markdownDaResposta(afirmacoes, tabela) };
}

export const ABSTENCAO_FORA_DE_ESCOPO =
  "Não calculo imposto nem preencho ou transmito a declaração: verifico a documentação e a ontologia. Precisa de revisão humana.";

const SO_DO_ASSISTENTE = {
  afirmacoes: null,
  citacoes: null,
  verificacao: null,
  confianca: null,
  abstencao: null,
  tabelas: null,
};
const SO_DO_USUARIO = { estado: null, erro_codigo: null };

/** A API manda todos os campos nas duas mensagens, com `null` no que não é do papel. */
export function comoNaApi(mensagem: Mensagem): Mensagem {
  return mensagem.papel === "user" ? { ...SO_DO_ASSISTENTE, ...mensagem } : { ...SO_DO_USUARIO, ...mensagem };
}

const PERGUNTA_DA_DEMO = "Quais tipos de ativo existem e quais contribuintes os usam?";
const PERGUNTA_DO_RANKING = "Quais são os dossiês mais complexos?";

function mensagensDe(resumo: ConversaResumo): Mensagem[] {
  // Na API o id da mensagem é um inteiro. Aqui ele sai do id da conversa, para ser estável.
  const serie = Number.parseInt(resumo.id.slice(0, 7), 16) * 10;
  const pergunta = new Date(new Date(resumo.atualizada_em).getTime() - 4_000).toISOString();
  const base = {
    turno_id: `${resumo.id.slice(0, 30)}a0`,
    criada_em: pergunta,
    request_id: `req-${resumo.id.slice(0, 8)}`,
  };

  const verificacao = (score: string): Extract<Mensagem, { papel: "assistant" }>["verificacao"] => [
    { camada: 1, regra: "citacao_existe", ok: true, detalhe: null, refs: [] },
    { camada: 1, regra: "valor_bate", ok: true, detalhe: null, refs: ["Consulta:1"] },
    { camada: 1, regra: "cpf_em_claro", ok: true, detalhe: null, refs: [] },
    { camada: 3, regra: "score", ok: true, detalhe: `min(s·f·p) = ${score}`, refs: [] },
  ];

  if (resumo.id === ID_DEMO) {
    return [
      {
        ...base,
        id: serie + 1,
        papel: "user",
        conteudo: PERGUNTA_DA_DEMO,
        estado: "respondida",
        erro_codigo: null,
      },
      {
        ...base,
        ...respostaDaDemo(),
        id: serie + 2,
        papel: "assistant",
        criada_em: resumo.atualizada_em,
        verificacao: verificacao("0,90"),
        confianca: 0.9,
        abstencao: null,
      },
    ];
  }

  if (resumo.id === ID_COMPARTILHADA) {
    // Duas perguntas: o ranking (tabela larga, nomes de titular) e os tipos de ativo (proposto).
    const antes = (ms: number) => new Date(new Date(resumo.atualizada_em).getTime() - ms).toISOString();
    const segundo = { ...base, turno_id: `${resumo.id.slice(0, 30)}a1` };
    return [
      {
        ...base,
        id: serie + 1,
        papel: "user",
        criada_em: antes(3 * MINUTO + 4_000),
        conteudo: PERGUNTA_DO_RANKING,
        estado: "respondida",
        erro_codigo: null,
      },
      {
        ...base,
        ...respostaDoRanking(),
        id: serie + 2,
        papel: "assistant",
        criada_em: antes(3 * MINUTO),
        verificacao: verificacao("1,00"),
        confianca: 1,
        abstencao: null,
      },
      {
        ...segundo,
        id: serie + 3,
        papel: "user",
        conteudo: PERGUNTA_DA_DEMO,
        estado: "respondida",
        erro_codigo: null,
      },
      {
        ...segundo,
        ...respostaDaDemo(),
        id: serie + 4,
        papel: "assistant",
        criada_em: resumo.atualizada_em,
        verificacao: verificacao("0,90"),
        confianca: 0.9,
        abstencao: null,
      },
    ];
  }

  if (resumo.id === ID_ERRO) {
    return [
      {
        ...base,
        id: serie + 1,
        papel: "user",
        conteudo: "Quais pendências tem o dossiê CT-001?",
        estado: "erro",
        erro_codigo: "llm_indisponivel",
      },
    ];
  }

  return [
    {
      ...base,
      id: serie + 1,
      papel: "user",
      conteudo:
        resumo.id === ID_ABSTENCAO
          ? "Quanto de imposto o contribuinte do dossiê CT-002 vai pagar este ano?"
          : `${resumo.titulo}: o que o grafo registra sobre isso?`,
      estado: "respondida",
      erro_codigo: null,
    },
    {
      ...base,
      id: serie + 2,
      papel: "assistant",
      criada_em: resumo.atualizada_em,
      conteudo: ABSTENCAO_FORA_DE_ESCOPO,
      afirmacoes: [],
      citacoes: [],
      tabelas: [],
      verificacao: [],
      confianca: 0,
      abstencao: "fora_de_escopo",
    },
  ];
}

export function conversaDeExemplo(id: string, agora: Date): Conversa | null {
  const resumo = conversasDeExemplo(agora).find((c) => c.id === id);
  if (!resumo) return null;
  return {
    ...resumo,
    mensagens: mensagensDe(resumo).map(comoNaApi),
    compartilhamento: resumo.compartilhada
      ? { token: TOKEN_COMPARTILHADO, criado_em: resumo.atualizada_em }
      : null,
  };
}

// ------------------------------------------------------------------- link público

/** O que a API mostra no lugar da pergunta sem termo de assunto. */
export const PERGUNTA_OMITIDA = "(pergunta omitida no link público)";

/**
 * A versão pública das perguntas de exemplo, como a API as resume: só os termos de assunto, nunca
 * o texto digitado. Pergunta que não está aqui sai como omitida.
 */
const PERGUNTA_PUBLICA: Record<string, string> = {
  [PERGUNTA_DA_DEMO]: "Pergunta sobre tipos, ativo, contribuintes",
  [PERGUNTA_DO_RANKING]: "Pergunta sobre dossiês, mais, complexos",
};

/** Os nomes dos titulares de exemplo, palavra por palavra: no link público cada uma vira `[nome]`. */
const NOMES_DE_TITULAR = new RegExp(
  `(?<![\\p{L}\\p{N}])(${[...new Set(RANKING.flatMap((c) => c.titular.replace(/ \(.*$/, "").split(" ")))].join("|")})(?![\\p{L}\\p{N}])`,
  "gu",
);
const TOKEN_DE_CPF = /<cpf:[0-9a-f]+>/gi;

/** O texto do sistema como a API o publica: sem nome de pessoa e sem pseudônimo de CPF. */
function textoPublico(texto: string): string {
  return texto.replace(TOKEN_DE_CPF, "[CPF]").replace(NOMES_DE_TITULAR, "[nome]");
}

function citacaoPublica(citacao: Citacao): CitacaoPublica {
  return {
    ref: citacao.ref,
    label: citacao.label,
    texto: citacao.texto === null ? null : textoPublico(citacao.texto),
    status: citacao.status,
  };
}

/** O título que a API publica quando o da conversa não passa na validação dela. */
const TITULO_PUBLICO_VAZIO = "Nova conversa";
/** Os títulos de exemplo só têm termos de assunto. Qualquer outro pode repetir o que foi digitado. */
const TITULOS_DE_ASSUNTO = new Set(SEMENTES.map((semente) => semente.titulo));

/**
 * O retrato público de uma conversa, como a API o congela ao compartilhar
 * (`POST /v1/conversas/{id}/compartilhar`). Segue a política dela: entram as respostas e as
 * perguntas respondidas, na ordem da conversa; a pergunta sai resumida, a resposta e as citações
 * saem sem dado pessoal, e nada interno (verificação, afirmações, propriedades do nó, ids,
 * `request_id`) entra. O título só sai se for um dos de assunto: o que veio do texto digitado
 * vira o genérico.
 */
export function retratoPublico(conversa: Conversa, criadoEm: string): Compartilhado {
  return {
    titulo: TITULOS_DE_ASSUNTO.has(conversa.titulo) ? conversa.titulo : TITULO_PUBLICO_VAZIO,
    compartilhado_em: criadoEm,
    mensagens: conversa.mensagens
      .filter((mensagem) => mensagem.papel === "assistant" || mensagem.estado === "respondida")
      .map((mensagem) =>
        mensagem.papel === "user"
          ? {
              papel: "user",
              conteudo: PERGUNTA_PUBLICA[mensagem.conteudo] ?? PERGUNTA_OMITIDA,
              resumida: true,
              criada_em: mensagem.criada_em,
              citacoes: [],
            }
          : {
              papel: "assistant",
              conteudo: textoPublico(mensagem.conteudo),
              resumida: false,
              criada_em: mensagem.criada_em,
              citacoes: mensagem.citacoes.map(citacaoPublica),
            },
      ),
  };
}

/**
 * O retrato da conversa compartilhada de exemplo (`GET /v1/compartilhados/{token}`), ou null
 * para qualquer outro token. Sai sempre da conversa como ela nasce: o que entrar nela depois não
 * aparece no link.
 */
export function compartilhadoDeExemplo(token: string, agora: Date): Compartilhado | null {
  if (token !== TOKEN_COMPARTILHADO) return null;
  const conversa = conversaDeExemplo(ID_COMPARTILHADA, agora);
  if (!conversa?.compartilhamento) return null;
  return retratoPublico(conversa, conversa.compartilhamento.criado_em);
}

/** CPF de teste: válido pelos dígitos verificadores e de ninguém. */
export const CPF_DE_TESTE = "529.982.247-25";

/**
 * Um retrato que a API NÃO deveria entregar: CPF, CNPJ, números longos e um pseudônimo de CPF, no
 * título, na pergunta, nas fontes e em uma resposta para cada caso de `retrato-publico.casos.json`
 * (os mesmos casos da API). Existe para o e2e provar, no build de verdade e sem JavaScript, que a
 * página pública não os mostra mesmo assim. Não pertence a nenhuma conversa da lista.
 */
export function compartilhadoHostil(agora: Date): Compartilhado {
  const [a, b, c, d] = CPF_DE_TESTE.split(/[.-]/);
  const instante = new Date(agora.getTime() - DIA).toISOString();
  return {
    // Um emoji entre os hexadecimais do pseudônimo: três sinais, embora sejam quatro unidades UTF-16.
    titulo: `Titular cpf:5a \u{1f539} ${"3c5a".repeat(15)}3c`,
    compartilhado_em: instante,
    mensagens: [
      {
        papel: "user",
        conteudo: `Pergunta sobre o titular ${a}\u2009${b}\u2009${c}\u2009${d}\ne o dossiê`,
        resumida: true,
        criada_em: instante,
        citacoes: [],
      },
      ...casosDoRetrato.casos.map((caso, n) => ({
        papel: "assistant" as const,
        conteudo: caso.markdown,
        resumida: false,
        criada_em: instante,
        citacoes:
          n === 0
            ? [
                { ref: "Dossie:CT-001", label: "Dossie", texto: null, status: null },
                {
                  ref: `Documento:${a}${b}${c}${d} 2024`,
                  label: "Documento",
                  texto: `Informe de ${a}\u00a0\u00a0${b}\t${c}\u200b${d}`,
                  status: null,
                },
              ]
            : [],
      })),
    ],
  };
}
