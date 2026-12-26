/** Mais que o intervalo entre os dois toques, ou cliques, de um duplo. */
export const TOQUE_DUPLO_MS = 500;

/**
 * O que a pessoa escolheu some no primeiro clique, e o segundo de um duplo cairia no que está debaixo: outra
 * conversa, o botão que confirma a exclusão ou o que desfaz o que ela acabou de fazer. Por um instante, o
 * lugar continua sendo de quem estava nele.
 */
export function guardarOLugar(elemento: Element): void {
  const { left, right, top, bottom } = elemento.getBoundingClientRect();
  const fim = new AbortController();
  const engolir = (evento: MouseEvent) => {
    const { clientX: x, clientY: y } = evento;
    if (x < left || x >= right || y < top || y >= bottom) return;
    // No `pointerdown`, isso também impede que o foco mude.
    evento.preventDefault();
    evento.stopPropagation();
  };
  for (const tipo of ["pointerdown", "click"] as const)
    window.addEventListener(tipo, engolir, { capture: true, signal: fim.signal });
  setTimeout(() => fim.abort(), TOQUE_DUPLO_MS);
}
