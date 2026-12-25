import { textoLegivel } from "@/lib/chat/cpf";

/*
 * As propriedades do grafo (ADRs 0001 e 0003) como a pessoa as lê no painel de fontes. O que a tela
 * não conhece aparece como veio, só sem os sublinhados.
 */

/** Nome de cada propriedade, na ordem do painel: do que se trata, valores e datas, de onde veio. */
const PROPRIEDADES: Record<string, string> = {
  tipo_codigo: "tipo",
  tipo: "tipo",
  natureza: "natureza",
  codigo: "código",
  verificacao_codigo: "verificação",
  situacao: "situação",
  pais: "país",
  exercicio: "exercício",
  ano_calendario: "ano-calendário",
  periodo: "período",
  data: "data",
  valor: "valor",
  moeda: "moeda",
  imposto: "imposto",
  reembolso: "reembolso",
  data_pagamento: "pagamento",
  quantidade: "quantidade",
  base: "base",
  fonte_dado: "fonte do dado",
  ano_inicio: "vigência desde",
  ano_fim: "vigência até",
  autoridade: "precedência",
  em_escopo: "em escopo",
  linhas: "linhas",
  origem: "origem",
  versao: "versão",
  // Como o número foi obtido: "contado em código a partir de…".
  derivacao: "cálculo",
  regra: "regra",
  fontes_confrontadas: "fontes confrontadas",
  descricao: "descrição",
  explicacao: "explicação",
};
const ORDEM = Object.keys(PROPRIEDADES);

/** Valores e nomes de consulta que não se leem só trocando os sublinhados por espaços. */
const VALORES: Record<string, string> = {
  alienacao: "alienação",
  aplicacao_exterior_14754: "aplicação no exterior (Lei 14.754)",
  aumento_capital: "aumento de capital",
  base_da_verificacao: "base da verificação",
  cessao_quotas: "cessão de quotas",
  consistencia: "consistência",
  contabil: "contábil",
  decisao_provisoria: "decisão provisória",
  declaracao: "declaração",
  distribuicao_lucros: "distribuição de lucros",
  doacao: "doação",
  doacao_efetuada: "doação efetuada",
  doacao_recebida: "doação recebida",
  ecac: "e-CAC",
  emprestimo: "empréstimo",
  ganho_capital: "ganho de capital",
  imposto_pago_darf: "imposto pago em DARF",
  llm: "IA",
  lucro_controlada_exterior: "lucro de controlada no exterior",
  lucros_dividendos: "lucros e dividendos",
  pagamento_dedutivel: "pagamento dedutível",
  ranking_complexidade: "ranking de complexidade",
  redacao_anterior: "redação anterior",
  rendimento_exclusivo: "rendimento de tributação exclusiva",
  rendimento_tributavel_pf_exterior: "rendimento tributável de pessoa física ou do exterior",
  rendimento_tributavel_pj: "rendimento tributável de pessoa jurídica",
  secoes_da_declaracao: "seções da declaração",
  verificacoes: "verificações",
};

/** A ordem de precedência entre as fontes, como a carga do grafo a define. */
const PRECEDENCIA: Record<number, string> = { 1: "1 (lei)", 2: "2 (Receita)", 3: "3 (escritório)" };

const DINHEIRO = new Set(["valor", "imposto", "reembolso"]);
const CONTAGEM = new Set(["linhas", "quantidade"]);
const MOEDA = /^[A-Z]{3}$/;
/** Duas casas, como a resposta escreve os valores. */
const CENTAVOS = { minimumFractionDigits: 2, maximumFractionDigits: 2 };

/** Propriedade desconhecida aparece com o próprio nome, só sem os sublinhados. */
export function rotuloDaPropriedade(nome: string): string {
  return PROPRIEDADES[nome] ?? nome.replaceAll("_", " ");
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
  return DINHEIRO.has(nome) && typeof valor === "number";
}

export function valorDaPropriedade(nome: string, cru: ValorSimples, moeda: string | null): ValorLegivel {
  if (typeof cru === "boolean") return { valor: cru ? "sim" : "não", forma: "palavra" };
  if (typeof cru === "number") {
    if (nome === "autoridade") return { valor: PRECEDENCIA[cru] ?? String(cru), forma: "palavra" };
    if (ehDinheiro(nome, cru)) {
      const estilo = moeda === null ? {} : { style: "currency" as const, currency: moeda };
      return { valor: cru.toLocaleString("pt-BR", { ...CENTAVOS, ...estilo }), forma: "codigo" };
    }
    if (CONTAGEM.has(nome)) {
      // Sem arredondar: uma fração de criptoativo tem oito casas.
      return { valor: cru.toLocaleString("pt-BR", { maximumFractionDigits: 20 }), forma: "codigo" };
    }
    // Ano, código e número de seção não levam separador de milhar.
    return { valor: String(cru), forma: "codigo" };
  }
  // A API marca nomes internos com crases, como em markdown. Aqui elas apareceriam escritas.
  if (/\s/.test(cru)) return { valor: textoLegivel(cru).replaceAll("`", ""), forma: "prosa" };
  const conhecido = VALORES[cru];
  if (conhecido !== undefined) return { valor: conhecido, forma: "palavra" };
  if (/^[a-z]+(_[a-z]+)*$/.test(cru)) return { valor: cru.replaceAll("_", " "), forma: "palavra" };
  const data = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(cru);
  if (data) return { valor: data.slice(1).filter(Boolean).reverse().join("/"), forma: "codigo" };
  return { valor: textoLegivel(cru), forma: "codigo" };
}
