/** Mais que o intervalo entre os dois toques, ou cliques, de um duplo. */
export const TOQUE_DUPLO_MS = 500;

/**
 * O que a pessoa escolheu some no primeiro clique, e o segundo de um duplo cairia no que está debaixo: outra
 * conversa, o botão que confirma a exclusão ou o que desfaz o que ela acabou de fazer. O gesto que começa logo
 * depois de `desde`, nesse lugar, ainda é de quem estava nele, até o clique, por mais que ela demore a soltar.
 */
export function guardarOLugar(elemento: Element, desde: number): void {
  const { left, right, top, bottom, height } = elemento.getBoundingClientRect();
  // O segundo toque não cai no mesmo ponto, e pode passar da borda.
  const folga = height / 2;
  const fim = new AbortController();
  const antesDeTodos = { capture: true, signal: fim.signal };
  let barrado = false;
  const barrar = (evento: MouseEvent) => {
    // No `pointerdown`, isso também impede que o foco mude.
    evento.preventDefault();
    evento.stopPropagation();
  };

  window.addEventListener(
    "pointerdown",
    (evento) => {
      const { clientX: x, clientY: y, timeStamp } = evento;
      // A hora em que o gesto começou, e não a de agora: com a página ocupada, ele espera na fila.
      const aTempo = timeStamp - desde < TOQUE_DUPLO_MS;
      const noLugar = x >= left - folga && x < right + folga && y >= top - folga && y < bottom + folga;
      barrado = aTempo && noLugar;
      if (barrado) barrar(evento);
      else if (!aTempo) fim.abort();
    },
    antesDeTodos,
  );
  window.addEventListener(
    "click",
    (evento) => {
      // O clique do teclado não tem contagem, e não é de gesto nenhum.
      if (barrado && evento.detail > 0) barrar(evento);
    },
    antesDeTodos,
  );
}
