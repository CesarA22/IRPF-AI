/**
 * Dados SINTÉTICOS para desenvolvimento, testes e capturas. Nada aqui vem de cliente real:
 * os dossiês CT-00x e os códigos TI-... são os do seed sintético do repositório.
 * O formato segue o contrato das issues #59 e #60 (src/lib/api/tipos.ts).
 */
import casosDoRetrato from "../src/test/retrato-publico.casos.json" with { type: "json" };
import { PENDENTES_NO_WEB } from "../src/test/retrato-publico.ts";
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
export const ID_BASE_LEGAL = "a7b6c9d8e0f1a25d4e3dfcebdac9b8a7";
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
    id: ID_BASE_LEGAL,
    titulo: "Base legal da verificação V03",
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

type MensagemAssistente = Extract<Mensagem, { papel: "assistant" }>;
export type RespostaDeExemplo = Pick<MensagemAssistente, "afirmacoes" | "citacoes" | "tabelas" | "conteudo">;

export function respostaDaDemo(): RespostaDeExemplo {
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

  return { afirmacoes, citacoes, tabelas: [tabela], conteudo: markdownDaResposta(afirmacoes, [tabela]) };
}

/** O mesmo markdown que o agente monta: resumo da IA, fatos em lista, tabelas e a nota de proposto. */
function markdownDaResposta(afirmacoes: Afirmacao[], tabelas: Tabela[]): string {
  const temProposto = afirmacoes.some((a) => a.sinalizacoes.includes("proposto"));
  const daIa = afirmacoes.filter((a) => a.origem === "llm").map((a) => a.texto);
  return [
    ...(daIa.length > 0 ? [`**Resumo:** ${daIa.join(" ")}`] : []),
    afirmacoes
      .filter((a) => a.origem === "codigo")
      .map((a) => `- ${a.texto}${a.sinalizacoes.includes("proposto") ? " _(proposto)_" : ""}`)
      .join("\n"),
    ...tabelas.map((tabela) =>
      [
        `**${tabela.titulo}**`,
        "",
        `| ${tabela.colunas.join(" | ")} |`,
        `|${tabela.colunas.map(() => "---").join("|")}|`,
        ...tabela.linhas.map((l) => `| ${l.join(" | ")} |`),
      ].join("\n"),
    ),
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
  /** Itens patrimoniais citados do dossiê: a chave, o identificador, o tipo e o país. */
  citados: [chave: string, identificador: string, tipo: string, pais: string][];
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
    citados: [
      ["apto-moema", "Apartamento em São Paulo/SP", "TI-IMOVEL", "BR"],
      ["conta-zurique", "Depósito em banco na Suíça", "TI-APLICACAO-EXTERIOR", "CH"],
    ],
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
    citados: [["acoes-boreal", "Carteira de ações na Boreal Corretora", "TI-ACOES-CUSTODIA", "BR"]],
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
    citados: [["casa-campinas", "Casa em Campinas/SP", "TI-IMOVEL", "BR"]],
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

export function respostaDoRanking(): RespostaDeExemplo {
  const refsDe = (c: Colocado) => [
    `Dossie:${c.dossie}`,
    ...c.citados.map(([chave]) => `ItemPatrimonial:${c.dossie}/${chave}`),
  ];
  const citacoes: Citacao[] = [
    {
      ref: "Consulta:1",
      label: "Consulta",
      status: null,
      origem: null,
      texto: null,
      props: {
        ferramenta: "ranking_complexidade",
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
      ...c.citados.map<Citacao>(([chave, identificador, tipo_codigo, pais]) => ({
        ref: `ItemPatrimonial:${c.dossie}/${chave}`,
        label: "ItemPatrimonial",
        status: null,
        origem: null,
        texto: null,
        props: { identificador, natureza: "ativo", id: `${c.dossie}/${chave}`, pais, tipo_codigo },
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

  return { afirmacoes, citacoes, tabelas: [tabela], conteudo: markdownDaResposta(afirmacoes, [tabela]) };
}

// -------------------------------------------------------- resposta da base legal

/** Um trecho do Manual da Receita Federal (público), como a carga o guarda. */
interface DispositivoDeExemplo {
  id: string;
  referencia: string;
  texto: string;
}

const MANUAL = "Fonte:rfb:manual-receita-federal";
const DISPOSITIVOS: DispositivoDeExemplo[] = [
  {
    id: "rfb:preenchimento:manual-mir/resumo#total-do-imposto-pago",
    referencia: "(-) Total do Imposto Pago",
    texto: [
      "Apresenta o somatório dos valores, do titular e dos dependentes, de:",
      "- Imposto de renda retido na fonte",
      "- Imposto complementar",
      "- Carnê-Leão",
      "- Imposto retido na fonte - Renda Variável",
      "- Imposto retido na fonte – RRA",
    ].join("\n"),
  },
  {
    id: "rfb:preenchimento:manual-mir/pagamentos-ou-doacoes/despesas-dedutiveis#carne-leao",
    referencia: "Carnê-Leão",
    texto: [
      "Imposto pago no Carnê-Leão pelo titular ou pelos seus dependentes",
      "Informe os pagamentos efetuados por meio de Darf (Documento de Arrecadação de Receitas Federais) no código de receita 0190.",
      "Preencha apenas com o valor do principal do Darf, independentemente da data em que tenha ocorrido o pagamento do imposto. O imposto vence no último dia útil do mês subsequente àquele em que os ganhos houverem sido percebidos. O carnê-leão está sujeito a encargos em caso de pagamento em atraso.",
      "Verifique os campos a serem preenchidos. Lembre-se que campos obrigatórios impedem a entrega da declaração se não preenchidos.",
      "A pessoa física residente no País que recebe rendimentos de pessoa física ou do exterior, quando não tributados na fonte no Brasil, está obrigada a efetuar o recolhimento mensal (carnê-leão) do imposto sobre a renda.",
      "O não pagamento do carnê-leão sujeita o contribuinte à multa de ofício de 50% do imposto devido.",
      "Para mais informações acesse: Como pagar .",
    ].join("\n"),
  },
  {
    id: "rfb:preenchimento:manual-mir/pagamentos-ou-doacoes/despesas-dedutiveis#imposto-complementar",
    referencia: "Imposto complementar",
    texto: [
      "Pagamento de imposto complementar realizado durante o ano",
      "Informe os pagamentos efetuados por meio de Darf (Documento de Arrecadação de Receitas Federais) no código de receita 0246, no curso do ano-calendário, até o último dia útil do mês de dezembro.",
      "O recolhimento complementar é um recolhimento facultativo que pode ser efetuado pelo contribuinte para antecipar o pagamento do imposto de renda devido na declaração, no caso de recebimento de rendimentos tributáveis de duas ou mais fontes pagadoras pessoa física e jurídica, ou mais de uma pessoa jurídica, ou, ainda, de apuração de resultado tributável da atividade rural.",
      "Por ser facultativo, não há data de vencimento do imposto, sendo incabível multa por atraso no pagamento de recolhimento complementar.",
      "Verifique os campos a serem preenchidos. Lembre-se que campos obrigatórios impedem a entrega da declaração se não preenchidos.",
    ].join("\n"),
  },
];

/** A base de uma verificação: a regra dela e os dispositivos que a fundamentam. */
export function respostaDaBaseLegal(): RespostaDeExemplo {
  const regra =
    "Todo DARF da relação do e-CAC (códigos 0190, 0246, 4600 e 6015) precisa de comprovante de arrecadação.";
  const doGrafo1 = { status: "aprovado", origem: "manual" } as const;
  const [primeiro, ...outros] = DISPOSITIVOS.map<Citacao>(({ id, referencia, texto }) => ({
    ref: `Dispositivo:${id}`,
    label: "Dispositivo",
    ...doGrafo1,
    texto,
    props: { texto, referencia, id },
  }));
  // Na ordem em que as afirmações as citam.
  const citacoes: Citacao[] = [
    {
      ref: "Consulta:1",
      label: "Consulta",
      status: null,
      origem: null,
      texto: null,
      props: { ferramenta: "base_da_verificacao", linhas: 1 },
    },
    {
      ref: "Verificacao:V03",
      label: "Verificacao",
      ...doGrafo1,
      texto: null,
      props: {
        nome: "DARFs sem comprovante",
        tipo: "completude",
        regra,
        codigo: "V03",
        fontes_confrontadas: "Relação de DARFs × comprovantes de arrecadação",
      },
    },
    primeiro!,
    {
      ref: MANUAL,
      label: "Fonte",
      ...doGrafo1,
      texto: null,
      props: {
        situacao: "vigente",
        tipo: "manual_oficial",
        id: "rfb:manual-receita-federal",
        autoridade: 2,
        titulo: "Manual da Receita Federal",
        versao: "IRPF 2026 (exercício 2026, ano-calendário 2025)",
      },
    },
    ...outros,
  ];

  const afirmacoes: Afirmacao[] = [
    {
      texto:
        "A base legal indicada para a verificação V03 é “(-) Total do Imposto Pago”, no Manual da Receita Federal; também são citados Carnê-Leão e Imposto complementar, no mesmo manual.",
      citacoes: citacoes.map((c) => c.ref),
      natureza: "fato_grafo",
      origem: "llm",
      confianca: 0.81,
      sinalizacoes: ["proposto"],
    },
    {
      texto: `V03 (completude), “DARFs sem comprovante”: ${regra}`,
      citacoes: ["Consulta:1", "Verificacao:V03"],
      natureza: "fato_grafo",
      origem: "codigo",
      confianca: 1,
      sinalizacoes: [],
    },
    ...DISPOSITIVOS.map<Afirmacao>(({ id, referencia }) => ({
      texto: `Fundamenta V03: ${referencia} (Manual da Receita Federal), dispositivo.`,
      citacoes: ["Consulta:1", "Verificacao:V03", `Dispositivo:${id}`, MANUAL],
      natureza: "norma",
      origem: "codigo",
      confianca: 0.9,
      sinalizacoes: ["proposto"],
    })),
  ];
  return { afirmacoes, citacoes, tabelas: [], conteudo: markdownDaResposta(afirmacoes, []) };
}

/**
 * O que a Receita orienta, citado por inteiro: o rótulo da fonte e, na linha de baixo, o texto dela entre
 * aspas, com as linhas da carga. O aprovado vem antes do proposto.
 */
export function respostaDaOrientacao(): RespostaDeExemplo {
  const [total, carneLeao] = DISPOSITIVOS as [DispositivoDeExemplo, DispositivoDeExemplo];
  const consulta: Citacao = {
    ref: "Consulta:1",
    label: "Consulta",
    status: null,
    origem: null,
    texto: null,
    props: { ferramenta: "busca_vetorial", linhas: 2 },
  };
  const fonte = respostaDaBaseLegal().citacoes.find(({ ref }) => ref === MANUAL)!;
  const citacoes: Citacao[] = [consulta];
  const afirmacoes = [
    {
      dispositivo: carneLeao,
      titulos: "Pagamentos ou doações > Despesas dedutíveis",
      status: "aprovado" as const,
    },
    { dispositivo: total, titulos: "Resumo", status: "proposto" as const },
  ].map<Afirmacao>(({ dispositivo: { id, referencia, texto }, titulos, status }) => {
    const ref = `Dispositivo:${id}`;
    citacoes.push({
      ref,
      label: "Dispositivo",
      status,
      origem: "manual",
      texto,
      props: { texto, referencia, id },
    });
    return {
      texto: `Manual da Receita Federal (IRPF 2026), “${titulos} > ${referencia}”:\n“${texto}”`,
      citacoes: [consulta.ref, ref, MANUAL],
      natureza: "orientacao_receita",
      origem: "codigo",
      confianca: 0.9,
      sinalizacoes: status === "proposto" ? ["proposto"] : [],
    };
  });
  citacoes.push(fonte);
  return { afirmacoes, citacoes, tabelas: [], conteudo: markdownDaResposta(afirmacoes, []) };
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
const PERGUNTA_DA_BASE_LEGAL = "Qual é a base legal da verificação V03?";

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

  if (resumo.id === ID_DEMO || resumo.id === ID_BASE_LEGAL) {
    const daDemo = resumo.id === ID_DEMO;
    return [
      {
        ...base,
        id: serie + 1,
        papel: "user",
        conteudo: daDemo ? PERGUNTA_DA_DEMO : PERGUNTA_DA_BASE_LEGAL,
        estado: "respondida",
        erro_codigo: null,
      },
      {
        ...base,
        ...(daDemo ? respostaDaDemo() : respostaDaBaseLegal()),
        id: serie + 2,
        papel: "assistant",
        criada_em: resumo.atualizada_em,
        verificacao: verificacao(daDemo ? "0,90" : "0,81"),
        confianca: daDemo ? 0.9 : 0.81,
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
  [PERGUNTA_DA_BASE_LEGAL]: "Pergunta sobre base, legal, verificação, V03",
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
      // O grupo pendente no web (#272) fica de fora: o e2e lê a mesma lista (`CASOS_NO_WEB`).
      ...casosDoRetrato.casos
        .filter((caso) => !PENDENTES_NO_WEB.has(caso.grupo))
        .map((caso, n) => ({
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
