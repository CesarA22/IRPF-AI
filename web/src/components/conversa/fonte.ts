import type { Citacao } from "@/lib/api/tipos";
import { chaveDaRef, rotuloDaPropriedade } from "./rotulos";

const MAX_PROPRIEDADES = 5;
/** Já aparecem no título da fonte, então não se repetem na lista de propriedades. */
const NO_TITULO = new Set(["nome", "codigo", "id", "ferramenta"]);

export interface PropriedadeDaFonte {
  nome: string;
  rotulo: string;
  valor: string;
  /** Texto corrido (tem espaço): vai na fonte de texto. Código e número vão em mono. */
  prosa: boolean;
}

export interface FonteDescrita {
  titulo: string;
  /** Chave estável do nó, quando o título é o nome. */
  chave: string | null;
  mono: boolean;
  /** Trecho citado ou, na falta dele, a descrição do nó. */
  descricao: string | null;
  propriedades: PropriedadeDaFonte[];
}

/**
 * O que o painel mostra de uma citação. O título é o nome do nó; consulta ao grafo não tem nome e
 * mostra a ferramenta. A API manda a descrição do nó entre as propriedades (`props.descricao`):
 * ela vira o texto da fonte quando não há trecho citado.
 */
export function descreverFonte(citacao: Citacao): FonteDescrita {
  const { props } = citacao;
  const chave = chaveDaRef(citacao.ref);
  const titulo =
    typeof props.nome === "string"
      ? { titulo: props.nome, chave, mono: false }
      : typeof props.ferramenta === "string"
        ? { titulo: props.ferramenta, chave: null, mono: true }
        : { titulo: chave, chave: null, mono: true };

  const descricaoDoNo = typeof props.descricao === "string" ? props.descricao : null;
  const descricao = citacao.texto ?? descricaoDoNo;
  const descricaoJaMostrada = citacao.texto === null && descricaoDoNo !== null;

  const propriedades = Object.entries(props)
    .filter(([nome, valor]) => {
      if (NO_TITULO.has(nome) || valor === null || typeof valor === "object") return false;
      return !(nome === "descricao" && descricaoJaMostrada);
    })
    .slice(0, MAX_PROPRIEDADES)
    .map(([nome, valor]) => ({
      nome,
      rotulo: rotuloDaPropriedade(nome),
      valor: String(valor),
      prosa: typeof valor === "string" && /\s/.test(valor),
    }));

  return { ...titulo, descricao, propriedades };
}
