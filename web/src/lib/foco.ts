/**
 * Foco inicial de gaveta e folha: vai para o próprio diálogo, não para o primeiro botão.
 * Com o foco no botão de fechar, a dica dele abria sozinha e o primeiro Esc fechava só a dica.
 * O leitor de tela anuncia o título do diálogo do mesmo jeito.
 */
export function focarNoDialogo(evento: Event): void {
  evento.preventDefault();
  if (evento.currentTarget instanceof HTMLElement) evento.currentTarget.focus();
}
