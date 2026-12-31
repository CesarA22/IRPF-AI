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
 * Leva o foco ao elemento. `anel`: só quem veio pelo teclado o vê; sem dizer, o navegador decide. O menu de
 * opções abre cancelando o evento do ponteiro, e o navegador, sem saber que houve um, desenharia o anel para o
 * mouse também.
 */
export function focar(elemento: HTMLElement | null | undefined, anel?: boolean): void {
  // A opção ainda não está nos tipos do TypeScript. O navegador que não a conhece só desenha o anel.
  elemento?.focus({ focusVisible: anel } as FocusOptions);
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
