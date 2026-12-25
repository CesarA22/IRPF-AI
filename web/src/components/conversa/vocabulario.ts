import { textoLegivel } from "@/lib/chat/cpf";

/*
 * As propriedades do grafo (ADRs 0001 e 0003) como a pessoa as lê no painel de fontes. Os nomes e os
 * valores vêm da API, então as consultas são a `Map`: num objeto, `constructor` e outros nomes que
 * ele herda devolveriam uma função.
 */

/**
 * O que a propriedade guarda, quando não é texto livre nem código. Só o vocabulário é traduzido e só
 * a data muda de formato: a discriminação de um bem pode ser "2026-03", e tem de aparecer assim.
 */
type Especie = "vocabulario" | "data" | "dinheiro" | "contagem" | "precedencia" | "calculo";

/** Na ordem do painel: do que se trata, valores e datas, de onde veio. */
const PROPRIEDADES = new Map<string, { rotulo: string; especie?: Especie }>([
  ["tipo_codigo", { rotulo: "tipo" }],
  ["tipo", { rotulo: "tipo", especie: "vocabulario" }],
  ["natureza", { rotulo: "natureza", especie: "vocabulario" }],
  ["codigo", { rotulo: "código" }],
  ["verificacao_codigo", { rotulo: "verificação" }],
  ["situacao", { rotulo: "situação", especie: "vocabulario" }],
  ["pais", { rotulo: "país" }],
  ["exercicio", { rotulo: "exercício" }],
  ["ano_calendario", { rotulo: "ano-calendário" }],
  ["periodo", { rotulo: "período", especie: "data" }],
  ["data", { rotulo: "data", especie: "data" }],
  ["valor", { rotulo: "valor", especie: "dinheiro" }],
  ["moeda", { rotulo: "moeda" }],
  ["imposto", { rotulo: "imposto", especie: "dinheiro" }],
  ["reembolso", { rotulo: "reembolso", especie: "dinheiro" }],
  ["data_pagamento", { rotulo: "pagamento", especie: "data" }],
  ["quantidade", { rotulo: "quantidade", especie: "contagem" }],
  ["base", { rotulo: "base", especie: "vocabulario" }],
  ["fonte_dado", { rotulo: "fonte do dado", especie: "vocabulario" }],
  ["ano_inicio", { rotulo: "vigência desde" }],
  ["ano_fim", { rotulo: "vigência até" }],
  ["autoridade", { rotulo: "precedência", especie: "precedencia" }],
  ["em_escopo", { rotulo: "em escopo" }],
  ["ferramenta", { rotulo: "consulta", especie: "vocabulario" }],
  ["linhas", { rotulo: "linhas", especie: "contagem" }],
  ["origem", { rotulo: "origem", especie: "vocabulario" }],
  ["versao", { rotulo: "versão" }],
  // Como o número foi obtido: "contado em código a partir de…".
  ["derivacao", { rotulo: "cálculo", especie: "calculo" }],
  ["regra", { rotulo: "regra" }],
  ["fontes_confrontadas", { rotulo: "fontes confrontadas" }],
  ["descricao", { rotulo: "descrição" }],
  ["explicacao", { rotulo: "explicação" }],
]);
const ORDEM = [...PROPRIEDADES.keys()];

/** Os valores de vocabulário que não se leem só trocando os sublinhados por espaços. */
const VOCABULARIO = new Map([
  ["alienacao", "alienação"],
  ["aplicacao_exterior_14754", "aplicação no exterior (Lei 14.754)"],
  ["aumento_capital", "aumento de capital"],
  ["base_da_verificacao", "base da verificação"],
  ["cessao_quotas", "cessão de quotas"],
  ["consistencia", "consistência"],
  ["contabil", "contábil"],
  ["decisao_provisoria", "decisão provisória"],
  ["declaracao", "declaração"],
  ["distribuicao_lucros", "distribuição de lucros"],
  ["doacao", "doação"],
  ["doacao_efetuada", "doação efetuada"],
  ["doacao_recebida", "doação recebida"],
  ["ecac", "e-CAC"],
  ["emprestimo", "empréstimo"],
  ["ganho_capital", "ganho de capital"],
  ["imposto_pago_darf", "imposto pago em DARF"],
  ["llm", "IA"],
  ["lucro_controlada_exterior", "lucro de controlada no exterior"],
  ["lucros_dividendos", "lucros e dividendos"],
  ["pagamento_dedutivel", "pagamento dedutível"],
  ["ranking_complexidade", "ranking de complexidade"],
  ["redacao_anterior", "redação anterior"],
  ["rendimento_exclusivo", "rendimento de tributação exclusiva"],
  ["rendimento_tributavel_pf_exterior", "rendimento tributável de pessoa física ou do exterior"],
  ["rendimento_tributavel_pj", "rendimento tributável de pessoa jurídica"],
  ["secoes_da_declaracao", "seções da declaração"],
  ["verificacoes", "verificações"],
]);

/** A ordem de precedência entre as fontes, como a carga do grafo a define. */
const PRECEDENCIA = new Map([
  [1, "1 (lei)"],
  [2, "2 (Receita)"],
  [3, "3 (escritório)"],
]);

const MOEDA = /^[A-Z]{3}$/;
/** Duas casas, como a resposta escreve os valores. */
const CENTAVOS = { minimumFractionDigits: 2, maximumFractionDigits: 2 };

/** Propriedade desconhecida aparece com o próprio nome, só sem os sublinhados. */
export function rotuloDaPropriedade(nome: string): string {
  return PROPRIEDADES.get(nome)?.rotulo ?? textoLegivel(nome).replaceAll("_", " ");
}

/** Para ordenar: as conhecidas na ordem do painel, e as outras depois, como vieram. */
export function ordemDaPropriedade(nome: string): number {
  const posicao = ORDEM.indexOf(nome);
  return posicao === -1 ? ORDEM.length : posicao;
}

export type ValorSimples = string | number | boolean;

/** Lista e objeto ficam de fora do painel. */
export function ehValorSimples(valor: unknown): valor is ValorSimples {
  return typeof valor === "string" || typeof valor === "number" || typeof valor === "boolean";
}

export interface ValorLegivel {
  valor: string;
  /** Código, número e data vão em mono. Palavra e prosa, na fonte de texto; prosa ocupa a linha toda. */
  forma: "codigo" | "palavra" | "prosa";
}

/** A moeda dos valores do nó, ou null se ela não tem a forma de um código (ISO 4217). */
export function moedaDe(props: Readonly<Record<string, unknown>>): string | null {
  const moeda = props.moeda ?? "BRL"; // o padrão do grafo
  return typeof moeda === "string" && MOEDA.test(moeda) ? moeda : null;
}

/** Diz se a propriedade é um valor em dinheiro, que sai já com a moeda. */
export function ehDinheiro(nome: string, valor: unknown): boolean {
  return PROPRIEDADES.get(nome)?.especie === "dinheiro" && typeof valor === "number";
}

function numeroLegivel(numero: number, especie: Especie | undefined, moeda: string | null): ValorLegivel {
  if (especie === "precedencia") {
    return { valor: PRECEDENCIA.get(numero) ?? String(numero), forma: "palavra" };
  }
  if (especie === "dinheiro") {
    const estilo = moeda === null ? {} : { style: "currency" as const, currency: moeda };
    return { valor: numero.toLocaleString("pt-BR", { ...CENTAVOS, ...estilo }), forma: "codigo" };
  }
  if (especie === "contagem") {
    // Sem arredondar: uma fração de criptoativo tem oito casas.
    return { valor: numero.toLocaleString("pt-BR", { maximumFractionDigits: 20 }), forma: "codigo" };
  }
  // Ano, código e número de seção não levam separador de milhar.
  return { valor: String(numero), forma: "codigo" };
}

export function valorDaPropriedade(nome: string, cru: ValorSimples, moeda: string | null): ValorLegivel {
  const especie = PROPRIEDADES.get(nome)?.especie;
  if (typeof cru === "boolean") return { valor: cru ? "sim" : "não", forma: "palavra" };
  if (typeof cru === "number") return numeroLegivel(cru, especie, moeda);
  const texto = textoLegivel(cru);
  // Um termo de vocabulário é uma palavra só. Com espaço, é texto livre num campo que não o esperava.
  if (especie === "vocabulario" && !/\s/.test(cru)) {
    return { valor: VOCABULARIO.get(cru) ?? texto.replaceAll("_", " "), forma: "palavra" };
  }
  const data = especie === "data" ? /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(cru) : null;
  if (data) return { valor: data.slice(1).filter(Boolean).reverse().join("/"), forma: "codigo" };
  return {
    // No cálculo, a API marca os nomes internos com crases, como em markdown. Aqui elas apareceriam.
    valor: especie === "calculo" ? texto.replaceAll("`", "") : texto,
    forma: /\s/.test(texto) ? "prosa" : "codigo",
  };
}
