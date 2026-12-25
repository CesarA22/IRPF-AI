/**
 * As linhas das conversas na página. A mesma conversa pode ter mais de uma: a que está saindo de um grupo
 * de data e a que entrou em outro, a da barra e a da gaveta. Só uma responde: as outras são `inert`.
 */

/** A linha em que a pessoa mexe na conversa, se ela está à vista. */
export function linhaDa(conversaId: string, onde: ParentNode = document): HTMLElement | undefined {
  const linhas = onde.querySelectorAll<HTMLElement>(`[data-conversa="${conversaId}"]`);
  return [...linhas].find((linha) => linha.closest("[inert]") === null);
}

const controlesDe = (linha: HTMLElement) => [
  ...linha.querySelectorAll<HTMLElement>("a, button, input, form"),
];

/**
 * A conversa mudou de grupo, e a linha de antes está saindo: quem estava nela continua na nova, no mesmo
 * controle e com a mesma seleção no nome que escrevia.
 */
export function acompanharOFoco(lista: HTMLElement): void {
  const ativo = document.activeElement;
  // Com o menu de opções aberto, o lugar da pessoa é o botão dele. O menu fecha ao perder o foco.
  const botaoDoMenu = ativo?.closest('[role="menu"]')?.getAttribute("aria-labelledby");
  const deAntes = botaoDoMenu ? document.getElementById(botaoDoMenu) : ativo;
  const saindo = deAntes?.closest<HTMLElement>("[data-conversa]");
  if (!(deAntes instanceof HTMLElement) || !saindo?.closest("[inert]") || !lista.contains(saindo)) return;
  const nova = linhaDa(saindo.dataset.conversa!, lista);
  const destino = nova && controlesDe(nova)[controlesDe(saindo).indexOf(deAntes)];
  destino?.focus();
  if (deAntes instanceof HTMLInputElement && destino instanceof HTMLInputElement) {
    const { selectionStart, selectionEnd, selectionDirection } = deAntes;
    destino.setSelectionRange(selectionStart, selectionEnd, selectionDirection ?? undefined);
  }
}
