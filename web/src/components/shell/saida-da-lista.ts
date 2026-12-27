/** O que acontece na tela quando uma conversa sai da lista: o que a pessoa ouve e para onde vai o foco. */
import { tituloLegivel } from "@/lib/chat/cpf";
import { useSaidas } from "@/lib/chat/provedor";
import type { Arquivo, AvisoDeSaida, DaLista, Saida } from "@/lib/chat/saidas";
import { focar } from "@/lib/foco";
import { useAnunciar } from "./anuncios";
import { alcancavel, focarNaLista, lugarDaPessoa } from "./linhas";

const FEITA: Record<Saida, string> = {
  excluir: "Conversa excluída.",
  arquivar: "Conversa arquivada.",
  desarquivar: "Conversa desarquivada.",
};

export const DESFEITA: Record<Saida, string> = {
  excluir: "Conversa restaurada.",
  arquivar: FEITA.desarquivar,
  desarquivar: FEITA.arquivar,
};

/**
 * O que há a dizer de uma saída. Cabe em uma linha do aviso, até na gaveta da tela de 320 px: ele não muda de
 * altura com a fase. Na exclusão que não foi confirmada, quem diz é o diálogo dela.
 */
export function textoDaSaida(saida: Saida, fase: AvisoDeSaida["fase"]): string {
  if (fase === "naoSaiu")
    return `${saida === "arquivar" ? "Arquivamento" : "Desarquivamento"} não confirmado.`;
  if (fase === "naoVoltou") return "Não foi possível confirmar a volta.";
  return fase === "tarde" ? "Não dá mais para desfazer." : FEITA[saida];
}

/** Com o nome da conversa: quem ouve pode já estar em outra. */
export const comNome = (texto: string, titulo: string) => `${texto} ${tituloLegivel(titulo)}`;

const daParaDesfazer = (saida: Saida, { titulo }: DaLista) =>
  comNome(`${FEITA[saida]} Dá para desfazer no fim da lista.`, titulo);

/**
 * A conversa saiu da lista. Pelo teclado, o foco vai para o aviso, e não para o desfazer dele: um Enter a
 * mais não desfaz. Pelo ponteiro, ou se o aviso não pode receber o foco, a pessoa ouve que dá para desfazer.
 */
export function depoisDeSair(
  saida: Saida,
  conversa: DaLista,
  peloTeclado: boolean,
  anunciar: (texto: string) => void,
): void {
  const seletor = `[data-aviso="${conversa.id}"]`;
  const aviso = alcancavel(seletor);
  if (peloTeclado && aviso) {
    focar(aviso, true);
    if (document.activeElement === aviso) return;
  }
  // O aviso que está na página e ninguém alcança é o da gaveta que fecha. Ela mesma devolve o foco, ao sair.
  if (aviso || !document.querySelector(seletor)) focarNaLista(null, { anel: peloTeclado });
  anunciar(daParaDesfazer(saida, conversa));
}

/**
 * Arquivar e desarquivar, pela linha da conversa ou pelo aviso do que não foi confirmado. Quem pediu conta o
 * desfecho uma vez, mesmo que a linha e a barra de onde pediu já não estejam na página.
 */
export function useArquivar() {
  const saidas = useSaidas();
  const anunciar = useAnunciar();
  return async (pedida: DaLista, saida: Arquivo, peloTeclado: boolean) => {
    const desfecho = await saidas.arquivar(pedida, saida);
    if (desfecho === "nada") return;
    const conversa = { id: pedida.id, titulo: saidas.nomeDe(pedida) };
    if (desfecho === "naoSaiu") return anunciar(comNome(textoDaSaida(saida, desfecho), conversa.titulo));
    const lugar = lugarDaPessoa();
    const nela = lugar?.closest(`[data-conversa="${conversa.id}"], [data-aviso="${conversa.id}"]`);
    // Uma releitura já sem a conversa leva a linha, e deixa sem lugar quem usa o teclado.
    const semLugar = peloTeclado && lugar === document.body;
    // Quem foi para outro lugar enquanto a resposta não vinha continua lá.
    if (nela || semLugar) depoisDeSair(saida, conversa, peloTeclado, anunciar);
    else anunciar(daParaDesfazer(saida, conversa));
  };
}
