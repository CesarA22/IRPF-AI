import type { Citacao } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import { chaveDaRef } from "./rotulos";
import {
  ehDinheiro,
  ehValorSimples,
  moedaDe,
  ordemDaPropriedade,
  rotuloDaPropriedade,
  valorDaPropriedade,
  type ValorLegivel,
} from "./vocabulario";

const MAX_PROPRIEDADES = 8;

/**
 * A propriedade que diz o que o nó é, quando não é `nome`. Saldo, movimento e fato fiscal não têm
 * nome: vale o que eles registram.
 */
const NOME_DO_NO = new Map([
  ["Consulta", "ferramenta"],
  ["Dispositivo", "referencia"],
  ["Documento", "tipo_codigo"],
  ["FatoFiscal", "natureza"],
  ["Fonte", "titulo"],
  ["Interpretacao", "referencia"],
  ["ItemPatrimonial", "identificador"],
  ["Movimento", "tipo"],
  ["PessoaFisica", "rotulo"],
  ["Saldo", "valor"],
]);

/** As propriedades que são a chave de algum tipo de nó. */
const CHAVES = new Set(["id", "codigo", "numero", "hash", "cnpj", "id_pseudonimo"]);
/** Propriedades que trazem o texto da fonte quando não há trecho citado, na ordem. */
const TEXTOS = ["descricao", "explicacao", "texto"];

/** CNPJ, só com algarismos ou com letras. */
const CNPJ = /^([0-9A-Z]{2})([0-9A-Z]{3})([0-9A-Z]{3})([0-9A-Z]{4})(\d{2})$/;
/** Hash de documento ou pseudônimo de pessoa: o começo basta para distinguir um do outro. */
const HASH = /^[0-9a-f]{32,}$/i;

export interface PropriedadeDaFonte extends ValorLegivel {
  nome: string;
  rotulo: string;
}

export interface FonteDescrita {
  titulo: string;
  /** O título é a própria chave do nó. */
  mono: boolean;
  /** A chave estável do nó, quando o título é o nome. */
  chave: string | null;
  /** Trecho citado ou, na falta dele, a descrição do nó. */
  descricao: string | null;
  propriedades: PropriedadeDaFonte[];
}

/** A chave como aparece. Quem abre a fonte ou compara com as propriedades usa a original. */
function chaveLegivel(label: string, original: string): string {
  const chave = textoLegivel(original);
  if (label === "SecaoDeclaracao" || label === "Consulta") return `nº ${chave}`;
  if (label === "PessoaJuridica") return chave.replace(CNPJ, "$1.$2.$3/$4-$5");
  return HASH.test(chave) ? `${chave.slice(0, 12)}…` : chave;
}

/** O nome do nó e a propriedade de onde ele saiu. Sem nome, o título é a chave. */
export function nomeDaFonte({ ref, label, props }: Citacao) {
  const campo = NOME_DO_NO.get(label) ?? "nome";
  const cru = props[campo];
  if (!ehValorSimples(cru)) {
    return { titulo: chaveLegivel(label, chaveDaRef(ref)), mono: true, campo: null };
  }
  const { valor, forma } = valorDaPropriedade(campo, cru, moedaDe(props));
  const titulo = forma === "palavra" ? valor.charAt(0).toUpperCase() + valor.slice(1) : valor;
  return { titulo, mono: false, campo };
}

/** O que o painel mostra de uma citação. Nada se repete entre o título, a chave, o texto e a lista. */
export function descreverFonte(citacao: Citacao): FonteDescrita {
  const { ref, label, origem } = citacao;
  const props = origem === null ? citacao.props : { ...citacao.props, origem };
  const { titulo, mono, campo } = nomeDaFonte(citacao);
  const chave = chaveDaRef(ref);
  // A consulta não tem chave própria: embaixo vai o nome da ferramenta como a API o mandou.
  const embaixo =
    campo === "ferramenta" ? textoLegivel(String(props.ferramenta)) : chaveLegivel(label, chave);

  const doNo = TEXTOS.map((nome) => props[nome]).find((texto) => typeof texto === "string");
  const descricao = citacao.texto ?? doNo ?? null;

  const moeda = moedaDe(props);
  const comMoeda = moeda !== null && Object.entries(props).some(([nome, valor]) => ehDinheiro(nome, valor));
  const jaAparece = (nome: string, valor: unknown) =>
    nome === campo ||
    (CHAVES.has(nome) && String(valor) === chave) ||
    (TEXTOS.includes(nome) && valor === descricao) ||
    (nome === "moeda" && comMoeda);

  const propriedades = Object.entries(props)
    .flatMap(([nome, valor]) =>
      ehValorSimples(valor) && !jaAparece(nome, valor)
        ? [{ nome, rotulo: rotuloDaPropriedade(nome), ...valorDaPropriedade(nome, valor, moeda) }]
        : [],
    )
    .sort((a, b) => ordemDaPropriedade(a.nome) - ordemDaPropriedade(b.nome))
    .slice(0, MAX_PROPRIEDADES);

  return {
    titulo,
    mono,
    chave: campo === null ? null : embaixo,
    descricao: descricao === null ? null : textoLegivel(descricao),
    propriedades,
  };
}
