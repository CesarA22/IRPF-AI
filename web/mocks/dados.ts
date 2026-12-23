/**
 * Dados SINTÉTICOS para desenvolvimento, testes e capturas. Nada aqui vem de cliente real:
 * os dossiês CT-00x e os códigos TI-... são os do seed sintético do repositório.
 * O formato segue o contrato das issues #59 e #60 (src/lib/api/tipos.ts).
 */
import type {
  Afirmacao,
  Citacao,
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
    id: "d4e3f6a5b7c8d92a1b0ac9b8a7f6e5d4",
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

  // O mesmo markdown que o agente monta: afirmações em lista, tabela e a nota de proposto.
  const conteudo = [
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
    "_Itens marcados como proposto ainda não foram aprovados pelo escritório._",
  ].join("\n\n");

  return { afirmacoes, citacoes, tabelas: [tabela], conteudo };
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

function mensagensDe(resumo: ConversaResumo): Mensagem[] {
  // Na API o id da mensagem é um inteiro. Aqui ele sai do id da conversa, para ser estável.
  const serie = Number.parseInt(resumo.id.slice(0, 7), 16) * 10;
  const pergunta = new Date(new Date(resumo.atualizada_em).getTime() - 4_000).toISOString();
  const base = {
    turno_id: `${resumo.id.slice(0, 30)}a0`,
    criada_em: pergunta,
    request_id: `req-${resumo.id.slice(0, 8)}`,
  };

  if (resumo.id === ID_DEMO) {
    return [
      {
        ...base,
        id: serie + 1,
        papel: "user",
        conteudo: "Quais tipos de ativo existem e quais contribuintes os usam?",
        estado: "respondida",
        erro_codigo: null,
      },
      {
        ...base,
        ...respostaDaDemo(),
        id: serie + 2,
        papel: "assistant",
        criada_em: resumo.atualizada_em,
        verificacao: [
          { camada: 1, regra: "citacao_existe", ok: true, detalhe: null, refs: [] },
          { camada: 1, regra: "valor_bate", ok: true, detalhe: null, refs: ["Consulta:1"] },
          { camada: 1, regra: "cpf_em_claro", ok: true, detalhe: null, refs: [] },
          { camada: 3, regra: "score", ok: true, detalhe: "min(s·f·p) = 0,90", refs: [] },
        ],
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
      ? { token: "mock-token-somente-leitura", criado_em: resumo.atualizada_em }
      : null,
  };
}
