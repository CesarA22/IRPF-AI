/**
 * Foco inicial de gaveta e folha: vai para o próprio diálogo, não para o primeiro botão.
 * Com o foco no botão de fechar, a dica dele abria sozinha e o primeiro Esc fechava só a dica.
 * O leitor de tela anuncia o título do diálogo do mesmo jeito.
 */
export function focarNoDialogo(evento: Event): void {
  evento.preventDefault();
  if (evento.currentTarget instanceof HTMLElement) evento.currentTarget.focus();
}

/**
 * A pessoa está com o foco em outro lugar: escrevendo em um campo, em um menu ou diálogo aberto, ou no
 * aviso da conversa que saiu. O que fica na área de conteúdo não conta: é da tela que está saindo, ou da
 * que está entrando.
 */
export function focoEmUso(): boolean {
  if (typeof document === "undefined") return false;
  const ativo = document.activeElement;
  if (ativo === null || ativo.closest("#conteudo") !== null) return false;
  return ativo.closest('input, textarea, [role][data-state="open"], [data-aviso]') !== null;
}
